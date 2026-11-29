"""Stage 4b Task 2: the transform-store App getters are C method descriptors.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.3 and §3. ``ObjectClass.GetWorldLocation``,
``GetTranslate``, the six ``GetWorld*TG``, ``GetWorldRotation`` and
``GetRotation`` are fixed-function C getters (native/src/host/methods/object.def,
``_dauntless_host.install_fixed_getter``) reading the native transform store
by ``_xform``. Their Python bodies are deleted; the frozen copies'
(tests/helpers/oracle_app_getters.py) outcomes are recorded in
tests/fixtures/getter_vectors.json.gz (tests/helpers/answer_stream.py).

The differential: on every engine ObjectClass subclass that inherits a
getter, and on real objects of the kinds the engine builds (ships, planets,
a sun, a rock, a ProximityCheck, a waypoint, a placement, a torpedo), the C
getter's result has the recorded body's type and is equal slot for slot by
``float.hex`` AND by bit pattern (a NaN's sign is invisible to float.hex).
A stale handle raises StaleHandleError with the body's message and cause; a
malformed or missing ``_xform`` raises what the body raised. The Python
store branch is gone (our ruling, spec §5): a patched ``objects.get_store``
no longer steers the getter. ``Class.M = f`` still steers ``obj.M()``.
"""
import math
import operator
import random
import struct

import pytest

import _dauntless_host as _h

from engine.appc import c_getters, native_combat, objects
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.objects import ObjectClass
from engine.appc.transform_store import StaleHandleError
from tests.helpers import answer_stream as ans
from tests.helpers import oracle_app_getters as oracle
from tests.unit.test_stage4a_getter_differential import (
    _definer, _engine_classes, _import_engine, _recorded_classes)

_GETTERS = ("GetWorldLocation", "GetTranslate", "GetWorldForwardTG",
            "GetWorldBackwardTG", "GetWorldUpTG", "GetWorldDownTG",
            "GetWorldRightTG", "GetWorldLeftTG", "GetWorldRotation",
            "GetRotation")
_POINT_SLOTS = ("x", "y", "z")
_MATRIX_SLOTS = ("m00", "m01", "m02", "m10", "m11", "m12",
                 "m20", "m21", "m22")

# Edge values: signed zeros, NaNs of both signs, infinities, denormals.
_NAN = float("nan")
_EDGES = (0.0, -0.0, _NAN, -_NAN, math.inf, -math.inf, 5e-324, -5e-324,
          2.2250738585072014e-308, 1.7976931348623157e308, 1e-9, -1e6)


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen bodies' recorded outcomes, one stream per test."""
    yield from ans.stream(request, "getter", "getter")


def _bits(v):
    return struct.pack("<d", v)


def _shape(v):
    """A result as (type, ((slot, type, float.hex, bits), ...))."""
    slots = _MATRIX_SLOTS if type(v) is TGMatrix3 else _POINT_SLOTS
    out = []
    for s in slots:
        f = getattr(v, s)
        out.append((s, type(f), float.hex(f) if type(f) is float else f,
                    _bits(f) if type(f) is float else None))
    return type(v), tuple(out)


def _outcome(call, obj):
    try:
        return ("value",) + _shape(call(obj))
    except Exception as e:  # noqa: BLE001 - compared, not swallowed
        cause = e.__cause__
        return ("raise", type(e), str(e), type(cause),
                None if cause is None else str(cause), e.__suppress_context__)


def _subst(obj):
    """A stale handle's message names the handle (process history): the
    object's own `_xform` reads as ``<own>``."""
    try:
        i, g = (int(v) for v in vars(obj)["_xform"])
    except Exception:  # noqa: BLE001 - no handle of two ints: nothing named
        return ()
    return (("transform handle (%d, %d)" % (i, g),
             "transform handle (<own>)"),)


def _py(name, obj):
    """The frozen body's outcome (recording only)."""
    return lambda: _outcome(oracle.STORE_GETTERS[name], obj)


def _assert_same(obj, where):
    for name in _GETTERS:
        sub = _subst(obj)
        py = ans.want(name, _py(name, obj), subst=sub)
        # As a method call, unbound through the class, and bound: the same.
        for how, call in (("method", operator.methodcaller(name)),
                          ("unbound", lambda o: getattr(type(o), name)(o)),
                          ("bound", lambda o: getattr(o, name)())):
            c = ans.canon(_outcome(call, obj), subst=sub)
            assert c == py, (where, name, how, c, py)


def _place(xform, rng):
    pos = [rng.choice(_EDGES) if rng.random() < 0.3 else rng.uniform(-1e6, 1e6)
           for _ in range(3)]
    rot = [rng.choice(_EDGES) if rng.random() < 0.3 else rng.uniform(-1, 1)
           for _ in range(9)]
    _h.transform_set_position(xform[0], xform[1], *pos)
    _h.transform_set_rotation(xform[0], xform[1], rot)


# ── the table ───────────────────────────────────────────────────────────────

def test_the_fixed_table_lists_the_ten_store_getters():
    # ObjectClass's store getters among its C functions (C runtime phase 2
    # Task 8 made every ObjectClass method a C function: the store getters
    # are the ones that read the transform store).
    rows = [r for r in c_getters.table()
            if r[0] == "ObjectClass" and r[2].startswith("fixed:")
            and r[1] in _GETTERS]
    assert [(m, reads) for _q, m, reads, _doc in rows] == \
        [(m, "fixed:ObjectClass." + m) for m in _GETTERS]
    assert all(doc for *_rest, doc in rows)


@pytest.mark.parametrize("name", _GETTERS)
def test_each_is_a_fixed_c_descriptor_and_its_body_is_gone(name):
    d = ObjectClass.__dict__[name]
    assert type(d).__name__ == "method_descriptor", d
    assert _h.method_getter_target(d) == (ObjectClass, name,
                                          "fixed:ObjectClass." + name)
    assert (ObjectClass, name, "fixed:ObjectClass." + name) in \
        c_getters.INSTALLED


# ── the differential ────────────────────────────────────────────────────────

def test_every_engine_class_inherits_the_descriptor():
    _import_engine()
    for name in _GETTERS:
        installed = ObjectClass.__dict__[name]
        for cls in _engine_classes(ObjectClass):
            assert _definer(cls, name) is ObjectClass, (cls, name)
            assert getattr(cls, name) is installed


@pytest.mark.parametrize("configured", [True, False])
def test_every_inheriting_class_agrees_with_the_body(configured):
    """A bare instance of each class, given a live slot: random poses with
    the edge values; then the slot freed (stale); then no `_xform`. Before
    and after configure(): the store getters read no row."""
    _import_engine()
    if not configured:
        native_combat._unconfigure()    # the autouse reset configures again
    rng = random.Random(11)
    checked = 0
    for cls in _recorded_classes(ObjectClass):
        o = cls.__new__(cls)
        where = cls.__qualname__
        _assert_same(o, (where, "missing"))
        xform = _h.transform_alloc()
        o.__dict__["_xform"] = xform
        try:
            for _ in range(8):
                _place(xform, rng)
                _assert_same(o, (where, "live"))
        finally:
            _h.transform_free(*xform)
        _assert_same(o, (where, "freed"))
        checked += 1
    assert checked > 25, checked


def _kinds():
    """Real objects of the kinds the engine builds, through their own
    __init__."""
    import App
    from engine.appc.ai import ProximityCheck
    from engine.appc.placement import PlacementObject, Waypoint
    from engine.appc.planet import Planet, Sun
    from engine.appc.projectiles import Torpedo
    from engine.appc.ships import ShipClass
    rock = ShipClass()
    _h._test_set_rock(rock, True)
    return [ShipClass(), Planet(90.0), Sun(400.0), rock,
            ProximityCheck(), Waypoint(), PlacementObject(), Torpedo(),
            App.Placement(), ObjectClass()]


def test_real_objects_agree_after_set_translate_and_rotate():
    rng = random.Random(5)
    for o in _kinds():
        where = type(o).__qualname__
        for _ in range(6):
            o.SetTranslateXYZ(rng.uniform(-1e5, 1e5), rng.uniform(-1, 1),
                              rng.choice([0.0, -0.0, rng.uniform(-9, 9)]))
            axis = TGPoint3(rng.uniform(-1, 1), rng.uniform(-1, 1),
                            rng.uniform(-1, 1))
            axis.Unitize()
            m = TGMatrix3()
            m.MakeRotation(rng.uniform(-4, 4), axis)
            o.SetMatrixRotation(m)
            _assert_same(o, where)
            o.AlignToVectors(TGPoint3(rng.uniform(-1, 1), 1.0, 0.0),
                             TGPoint3(0.0, 0.0, 1.0))
            _assert_same(o, where)


def test_negation_flips_the_sign_bit_as_python_does():
    """Backward/Down/Left negate a column: -0.0 <-> 0.0 and a NaN's sign bit
    flip exactly as the body's unary minus."""
    o = ObjectClass()
    col = {0: (0.0, -0.0, _NAN), 1: (-0.0, -_NAN, math.inf),
           2: (5e-324, -_NAN, -0.0)}
    rot = [0.0] * 9
    for c, (a, b, cc) in col.items():
        rot[c], rot[3 + c], rot[6 + c] = a, b, cc
    _h.transform_set_rotation(*o._xform, rot)
    for name in ("GetWorldBackwardTG", "GetWorldDownTG", "GetWorldLeftTG"):
        got = getattr(o, name)()
        ans.hold(name, [_bits(getattr(got, s)) for s in _POINT_SLOTS],
                 lambda: [_bits(getattr(oracle.STORE_GETTERS[name](o), s))
                          for s in _POINT_SLOTS])
    left = o.GetWorldLeftTG()
    assert float.hex(left.x) == float.hex(-0.0)
    assert float.hex(left.y) == float.hex(0.0)
    assert math.copysign(1.0, left.z) == -math.copysign(1.0, _NAN)


# ── stale and malformed handles ─────────────────────────────────────────────

def _stale_cases():
    o = ObjectClass()
    i, g = o._xform
    return [(i, g + 1), (i + 10 ** 6, 0), (2 ** 32 - 1, 2 ** 32 - 1)]


@pytest.mark.parametrize("xform", _stale_cases())
def test_a_stale_handle_raises_the_bodys_stale_handle_error(xform):
    o = ObjectClass()
    o._xform = xform
    for name in _GETTERS:
        c = _outcome(operator.methodcaller(name), o)
        assert c[0] == "raise" and c[1] is StaleHandleError, (name, c)
        assert c[3] is RuntimeError and c[5] is True, (name, c)
    _assert_same(o, xform)


@pytest.mark.parametrize("bad", [
    (-1, 0), (0, -1), (2 ** 32, 0), (0, 2 ** 32 + 5), (2 ** 70, 0),
    (1.0, 0), (0, "0"), (True, 0), (0,), (0, 0, 0), (), [0, 0], None, 5,
    "ab", (2 ** 31, 2 ** 31)])
def test_a_malformed_xform_raises_what_the_body_raised(bad):
    o = ObjectClass()
    o._xform = bad
    _assert_same(o, repr(bad))


def test_a_tuple_subclass_and_an_int_subclass_go_the_bodys_way():
    class T(tuple):
        def __iter__(self):
            return iter((self[0], self[1]))

    class I(int):
        pass
    o = ObjectClass()
    i, g = o._xform
    for x in (T((i, g)), (I(i), g), (i, I(g))):
        o._xform = x
        _assert_same(o, repr(x))


def test_no_xform_raises_the_bodys_attribute_error():
    o = ObjectClass.__new__(ObjectClass)
    for name in _GETTERS:
        c = _outcome(operator.methodcaller(name), o)
        # Python's own message since Stage 4d removed TGObject's catch-all
        # (which raised a bare AttributeError("_xform")).
        assert c[:2] == ("raise", AttributeError) and "'_xform'" in c[2], \
            (name, c)
        with pytest.raises(AttributeError) as err:
            getattr(o, name)()
        assert err.value.name == "_xform", (name, err.value.name)
    _assert_same(o, "no _xform")


# ── the new rule: the native store, always ──────────────────────────────────

def test_a_patched_objects_get_store_does_not_steer_the_getters(monkeypatch):
    o = ObjectClass()
    o.SetTranslateXYZ(1.0, 2.0, 3.0)

    class Fake:
        def __getattr__(self, name):
            raise AssertionError("the getter called the patched store")
    monkeypatch.setattr(objects, "get_store", lambda: Fake())
    p = o.GetWorldLocation()
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)
    for name in _GETTERS:
        getattr(o, name)()


@pytest.mark.parametrize("nan", [False, True])
def test_each_call_returns_fresh_objects(nan):
    """Each call builds a new result: a write to one leaves the next call's
    and an earlier one's untouched. Checked by identity and bit pattern, so
    a NaN in the pose does not make it vacuous."""
    o = ObjectClass()
    v = _NAN if nan else 1.0
    o.SetTranslateXYZ(v, 2.0, 3.0)
    _h.transform_set_rotation(*o._xform, [v, 0.5, 0.25] * 3)
    for name in _GETTERS:
        a, b = getattr(o, name)(), getattr(o, name)()
        assert a is not b
        slots = _MATRIX_SLOTS if type(a) is TGMatrix3 else _POINT_SLOTS
        b_objs = [getattr(b, s) for s in slots]
        bits = [_bits(f) for f in b_objs]
        assert not any(getattr(a, s) is f for s, f in zip(slots, b_objs))
        for s in slots:
            setattr(a, s, 99.0)
        assert all(getattr(b, s) is f for s, f in zip(slots, b_objs))
        c = getattr(o, name)()
        assert c is not a and c is not b
        assert [_bits(getattr(c, s)) for s in slots] == bits


def test_the_dict_shortcut_and_getattr_agree_for_a_shadowing_class():
    """A class with `_xform` on its MRO (here a property) reads it through
    PyObject_GetAttr, as `self._xform` does; the dict copy is ignored."""
    real = ObjectClass()
    real.SetTranslateXYZ(7.0, 8.0, 9.0)

    class Shadow(ObjectClass):
        @property
        def _xform(self):
            return real.__dict__["_xform"]
    s = Shadow.__new__(Shadow)
    s.__dict__["_xform"] = (10 ** 6, 0)
    p = s.GetWorldLocation()
    assert (p.x, p.y, p.z) == (7.0, 8.0, 9.0)
    _assert_same(s, "shadow")


# ── patching still steers Python callers ────────────────────────────────────

@pytest.mark.parametrize("name", _GETTERS)
def test_an_assignment_on_the_class_steers_every_caller(name, monkeypatch):
    from engine.appc.ships import ShipClass
    installed = ObjectClass.__dict__[name]
    o, s = ObjectClass(), ShipClass()
    marker = object()
    monkeypatch.setattr(ObjectClass, name, lambda self: marker)
    assert getattr(o, name)() is marker
    assert getattr(s, name)() is marker
    assert operator.methodcaller(name)(s) is marker
    monkeypatch.undo()
    assert ObjectClass.__dict__[name] is installed
    ans.hold(name, _outcome(operator.methodcaller(name), s), _py(name, s),
             subst=_subst(s))
