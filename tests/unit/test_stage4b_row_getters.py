"""Stage 4b Task 3: the row and dict App getters are C method descriptors.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.3 and §3. ``ObjectClass.GetRadius``,
``PhysicsObjectClass.GetVelocity`` / ``GetVelocityTG`` /
``GetAccelerationTG``, ``ShipClass.IsDoingInSystemWarp`` / ``IsCloaked`` and
``CloakingSubsystem.IsCloaked`` are fixed-function C getters
(``c_getters._fixed()``, ``_dauntless_host.install_fixed_getter``). Their
Python bodies are deleted; the frozen copies live in
tests/helpers/oracle_app_getters.py (``ROW_GETTERS``).

The differential, in four modes: configured; pre-configure (built before
the first configure(), so no row yet and their owned values sit in
``__dict__``: Stage 7a D1); row-less (the forget-row helper); deferred (built
before configure(), then configured: configure() gave them rows and moved
the owned values into them). Since Stage 7a no mode switches the mirror off
with a live row: that state no longer exists. A result is compared by ``is`` for an object (an int stays
the dict's int) and by ``float.hex`` and bit pattern for a float or a point's
slots; an error by type, message, cause, context type, suppression and the
AttributeError ``name`` / ``obj`` that LOAD_ATTR attaches.
"""
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import math
import operator
import struct
import sys
import tracemalloc

import pytest

import _dauntless_host as _h

from engine.appc import c_getters
from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass, PhysicsObjectClass
from tests.helpers import oracle_app_getters as oracle
from tests.helpers.rowless import forget_row
from tests.unit.test_stage4a_getter_differential import (
    _definer, _engine_classes, _import_engine)

_GETTERS = tuple(oracle.ROW_GETTERS)
_NAN = float("nan")
_MODES = ("configured", "preconfigure", "rowless", "deferred")


def _classes():
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import CloakingSubsystem
    return {"ObjectClass": ObjectClass,
            "PhysicsObjectClass": PhysicsObjectClass,
            "ShipClass": ShipClass,
            "CloakingSubsystem": CloakingSubsystem}


def _bits(v):
    return struct.pack("<d", v)


def _value(v):
    if type(v) is TGPoint3:
        return ("point",) + tuple(
            (type(getattr(v, s)), float.hex(getattr(v, s)),
             _bits(getattr(v, s))) for s in ("x", "y", "z"))
    if type(v) is float:
        return ("float", float.hex(v), _bits(v))
    return ("object", v)


def _outcome(call, obj):
    try:
        return ("value",) + _value(call(obj))
    except Exception as e:  # noqa: BLE001 - compared, not swallowed
        cause, ctx = e.__cause__, e.__context__
        return ("raise", type(e), str(e), type(cause),
                None if cause is None else str(cause), type(ctx),
                e.__suppress_context__, getattr(e, "name", None),
                getattr(e, "obj", None) is obj)


def _same(a, b):
    """Two outcomes agree: objects by identity (an int computed afresh, such
    as an int product, by type and value), everything else by ==."""
    if a[:2] == ("value", "object") and b[:2] == ("value", "object"):
        x, y = a[2], b[2]
        return x is y or (type(x) is type(y) is int and x == y)
    return a == b


def _assert_same(obj, key, where):
    _cls, name = key
    py = _outcome(oracle.ROW_GETTERS[key], obj)
    for how, call in (("method", operator.methodcaller(name)),
                      ("bound", lambda o: getattr(o, name)()),
                      ("unbound", lambda o: getattr(type(o), name)(o))):
        c = _outcome(call, obj)
        assert _same(c, py), (where, key, how, c, py)
        if how == "method":
            got = c
    return got


# ── the table ───────────────────────────────────────────────────────────────

def test_the_fixed_table_lists_the_seven_row_getters():
    rows = {(q, m): gid for _mod, q, m, gid, _doc in c_getters._fixed()}
    for cls_name, name in _GETTERS:
        assert rows.get((cls_name, name)) == "%s.%s" % (cls_name, name)


@pytest.mark.parametrize("key", _GETTERS)
def test_each_is_a_fixed_c_descriptor_and_its_body_is_gone(key):
    cls = _classes()[key[0]]
    d = cls.__dict__[key[1]]
    assert type(d).__name__ == "method_descriptor", d
    gid = "fixed:%s.%s" % key
    assert _h.method_getter_target(d) == (cls, key[1], gid)
    assert (cls, key[1], gid) in c_getters.INSTALLED
    assert d.__doc__


def test_every_engine_class_inherits_the_descriptor_but_the_known_overrides():
    """Only ProximityCheck (its trigger radius) overrides one of them."""
    _import_engine()
    from engine.appc.ai import ProximityCheck
    overrides = {(ProximityCheck, "GetRadius")}
    seen = set()
    for key in _GETTERS:
        owner = _classes()[key[0]]
        installed = owner.__dict__[key[1]]
        for cls in _engine_classes(owner):
            definer = _definer(cls, key[1])
            if definer is not owner:
                seen.add((definer, key[1]))
                continue
            assert getattr(cls, key[1]) is installed
    assert seen == overrides


# ── bare instances of every inheriting class ────────────────────────────────

def test_every_inheriting_class_agrees_on_a_bare_instance():
    """`cls.__new__(cls)`: no row, no field in the dict (a NativeField reads
    as its descriptor; an owned field raises AttributeError)."""
    _import_engine()
    checked = 0
    for key in _GETTERS:
        owner = _classes()[key[0]]
        for cls in _engine_classes(owner):
            if _definer(cls, key[1]) is not owner:
                continue
            o = cls.__new__(cls)
            _assert_same(o, key, cls.__qualname__)
            checked += 1
    assert checked > 40, checked


# ── the four modes ──────────────────────────────────────────────────────────

def _build(mode, monkeypatch, make):
    """`make()`'s objects, in `mode`. make() sets their state as the engine
    does (attribute writes)."""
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


def _ship():
    from engine.appc.ships import ShipClass
    return ShipClass()


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("vel", [(1.5, -2.25, 3e-9), (0.0, -0.0, 1e300),
                                 (math.inf, _NAN, -_NAN), (-5e-324, 2.0, 3)])
def test_velocity_in_every_mode(mode, vel, monkeypatch):
    def make():
        p, s = PhysicsObjectClass(), _ship()
        for o in (p, s):
            o.SetVelocity(TGPoint3(*vel))
        return [p, s]
    for o in _build(mode, monkeypatch, make):
        if mode in ("configured", "deferred"):
            assert "_velocity" not in o.__dict__  # owned-guard: the row owns it
        if mode in ("preconfigure", "rowless"):
            assert "_velocity" in o.__dict__  # owned-guard: the dict holds it
        for name in ("GetVelocityTG", "GetVelocity"):
            out = _assert_same(o, ("PhysicsObjectClass", name), (mode, vel))
            assert out[1] == "point"


def test_a_never_set_velocity_row_reads_the_rows_zeros():
    """`_velocity` is not a point-or-none field: a row always holds a point
    (zeros until written), so a row whose velocity was never set reads
    (0, 0, 0), and `_velocity_state` 2 is not read by it. The unset and
    state-2 cases of a point-or-none field are the owned-read tests below."""
    def make():
        o = PhysicsObjectClass.__new__(PhysicsObjectClass)
        o.__dict__["_obj_id"] = -12345  # what register reads (GetObjID)
        nc.register(o, "Object")        # a row, its _velocity never set
        p = PhysicsObjectClass()
        p.SetVelocity(TGPoint3(1.0, 2.0, 3.0))
        _h.combat_set_i(handle_of(p), nc._fid("_velocity_state"), 2)
        return [o, p]
    for o in make():
        for name in ("GetVelocityTG", "GetVelocity"):
            out = _assert_same(o, ("PhysicsObjectClass", name), "configured")
            assert out[1] == "point", out


def test_a_bare_object_has_no_velocity():
    """No row and nothing in the dict: the descriptor's AttributeError (what
    Python raises; TGObject has no __getattr__ since Stage 4d)."""
    o = PhysicsObjectClass.__new__(PhysicsObjectClass)
    o.__dict__["_obj_id"] = -1
    out = _assert_same(o, ("PhysicsObjectClass", "GetVelocityTG"), "bare")
    assert out[:3] == ("raise", AttributeError, "_velocity"), out


def _stale_handle():
    return (nc._kind("Object") << nc._KIND_SHIFT) | (1 << 40)


@pytest.mark.parametrize("dict_value", [True, False])
def test_a_stale_handle_falls_back_to_the_dict(dict_value):
    o = PhysicsObjectClass.__new__(PhysicsObjectClass)
    native_set_handle(o, _stale_handle())
    if dict_value:
        o.__dict__["_velocity"] = TGPoint3(7.0, -0.0, _NAN)  # owned-guard: a stale-row fixture
    for name in ("GetVelocityTG", "GetVelocity"):
        out = _assert_same(o, ("PhysicsObjectClass", name), dict_value)
        assert out[0] == ("value" if dict_value else "raise"), out
    from engine.appc.ships import ShipClass
    s = ShipClass.__new__(ShipClass)
    native_set_handle(s, _stale_handle())
    s.__dict__["_acceleration"] = (1.0, 2.0, 3.0)  # owned-guard: a stale-row fixture
    _assert_same(s, ("PhysicsObjectClass", "GetAccelerationTG"), "stale")


# A malformed handle cannot exist since the handle is the native base's
# int64 (C runtime phase 2 Task 5): -1 (none) is the one other value.
@pytest.mark.parametrize("nslot", [-1])
def test_a_malformed_nslot_does_what_the_descriptor_does(nslot):  # name kept: deep_pytest.txt (generated) lists it
    o = PhysicsObjectClass.__new__(PhysicsObjectClass)
    native_set_handle(o, nslot)
    o.__dict__["_velocity"] = TGPoint3(1.0, 2.0, 3.0)  # owned-guard: a malformed-row fixture
    _assert_same(o, ("PhysicsObjectClass", "GetVelocityTG"), repr(nslot))
    from engine.appc.subsystems import CloakingSubsystem
    cloak = CloakingSubsystem.__new__(CloakingSubsystem)
    native_set_handle(cloak, nslot)
    cloak.__dict__["_cloak_state"] = 2  # owned-guard: a malformed-row fixture
    _assert_same(cloak, ("CloakingSubsystem", "IsCloaked"), repr(nslot))


def test_dict_values_that_are_not_points_go_through_point_copy():
    class P:
        x, y, z = 1, 2.5, False

    class NoZ:
        x, y = 1.0, 2.0
    for v in (P(), NoZ(), None, 5, TGPoint3(3, True, 2.0)):
        o = PhysicsObjectClass.__new__(PhysicsObjectClass)
        o.__dict__["_velocity"] = v  # owned-guard: a row-less fixture
        _assert_same(o, ("PhysicsObjectClass", "GetVelocityTG"), repr(v))


def test_velocity_is_one_fresh_point_per_call():
    """Configured: one TGPoint3 per call, built from the row (the old body
    built the descriptor's point, then copied it: two). Each call is a new
    object, and nothing else keeps a reference to it."""
    o = _ship()
    o.SetVelocity(TGPoint3(1.0, 2.0, 3.0))
    a, b = o.GetVelocityTG(), o.GetVelocityTG()
    assert a is not b
    assert sys.getrefcount(a) == 2      # `a` and the call's argument
    assert sys.getrefcount(o.GetVelocityTG()) == 2

    def peak(call, n=200):
        out = [None] * n
        tracemalloc.start()
        try:
            for i in range(n):
                out[i] = call()
            base = tracemalloc.get_traced_memory()[0]
            tracemalloc.reset_peak()
            out[0] = call()
            return tracemalloc.get_traced_memory()[1] - base
        finally:
            tracemalloc.stop()
    p = TGPoint3(1.0, 2.0, 3.0)
    one = peak(lambda: _h.point_copy(p))                  # one point built
    two = peak(lambda: _h.point_copy(_h.point_copy(p)))   # two points built
    got = peak(o.GetVelocityTG)
    old = peak(lambda: oracle.ROW_GETTERS[
        ("PhysicsObjectClass", "GetVelocityTG")](o))
    assert one < two, (one, two)
    assert got <= one, (got, one, two, old)
    assert old >= two, (got, one, two, old)


# ── GetAccelerationTG ───────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("acc", [None, (1.0, -0.0, _NAN), (3, 4.5, -6)])
def test_acceleration_in_every_mode(mode, acc, monkeypatch):
    def make():
        p, s = PhysicsObjectClass(), _ship()
        s._acceleration = acc
        return [p, s]
    for o in _build(mode, monkeypatch, make):
        out = _assert_same(o, ("PhysicsObjectClass", "GetAccelerationTG"),
                           (mode, acc))
        assert out[1] == "point", out


def test_acceleration_of_an_odd_dict_value_is_the_bodys():
    for a in ([1, 2, 3], {0: 1.0, 1: 2.0, 2: 3.0}, (1.0, 2.0), "abc", 7):
        p = PhysicsObjectClass.__new__(PhysicsObjectClass)
        p.__dict__["_acceleration"] = a  # owned-guard: not owned on a PhysicsObjectClass
        _assert_same(p, ("PhysicsObjectClass", "GetAccelerationTG"), repr(a))


# ── GetRadius ───────────────────────────────────────────────────────────────

_RADII = (1.5, 0.0, -2.0, _NAN, math.inf, 5, True)
_SCALES = (2.0, 1.0, 0.0, -0.0, -3.0, _NAN, math.inf, -math.inf, 5e-324, 3,
           0, -1)


@pytest.mark.parametrize("mode", _MODES)
def test_radius_in_every_mode(mode, monkeypatch):
    from engine.appc.planet import Planet
    from engine.rocks.rock import RockClass

    def make():
        out = []
        for r in _RADII:
            for s in _SCALES:
                for cls in (ObjectClass, PhysicsObjectClass):
                    o = cls()
                    o._radius, o._scale = r, s
                    out.append(o)
        out += [_ship(), Planet(90.0), RockClass()]
        return out
    ints = 0
    for o in _build(mode, monkeypatch, make):
        r = getattr(o, "_radius", None)
        out = _assert_same(o, ("ObjectClass", "GetRadius"),
                           (mode, r, getattr(o, "_scale", None)))
        if out[1] == "object" and type(out[2]) is int and out[2] == r:
            assert out[2] is r
            ints += 1
    # `_radius` / `_scale` are owned since Stage 7b Task 3: a row reads its
    # float (spec §8.1), so an int radius comes back as the dict's own int
    # only on an object that never had a row (a forgotten row hands its
    # float back).
    if mode == "preconfigure":
        assert ints >= 6
    else:
        assert ints == 0


def test_an_int_radius_with_no_scale_is_the_rows_float():
    """Owned since Stage 7b Task 3: the row holds a double (spec §8.1); a
    row-less object's dict keeps the int it was given."""
    o = ObjectClass()
    big = 10 ** 30
    o._radius, o._scale = big, 0.0
    assert type(o.GetRadius()) is float and o.GetRadius() == float(big)
    o._scale = 2.0
    assert o.GetRadius() == float(big) * 2.0
    forget_row(o)
    o._radius, o._scale = big, 0.0
    assert o.GetRadius() is big


@pytest.mark.parametrize("s", [10 ** 400, "2", None, [1], 2 ** 53 + 1])
def test_a_scale_the_row_cannot_hold_is_the_bodys_arithmetic(s):
    """Dict values no setter accepts: the body's comparison, isfinite and
    product run as Python runs them (TypeError, OverflowError). Owned since
    Stage 7b Task 3, so only a row-less object's dict can hold them."""
    o = ObjectClass()
    forget_row(o)
    o.__dict__["_scale"] = s  # owned-guard: row-less, the dict is the truth
    for r in (2.0, 3):
        o.__dict__["_radius"] = r  # owned-guard: row-less, the dict is the truth
        _assert_same(o, ("ObjectClass", "GetRadius"), (r, s))


def test_a_numeric_subclass_runs_its_own_operators():
    class F(float):
        def __gt__(self, other):
            return False

        def __rmul__(self, other):
            return "rmul"

    class R(float):
        def __mul__(self, other):
            return "mul"
    o = ObjectClass()
    forget_row(o)       # owned (Stage 7b Task 3): only a dict keeps a subclass
    for r, s in ((2.0, F(3.0)), (R(2.0), 3.0), (2.0, F(-1.0))):
        o.__dict__["_radius"], o.__dict__["_scale"] = r, s  # owned-guard: row-less, the dict is the truth
        _assert_same(o, ("ObjectClass", "GetRadius"), (r, s))


def test_torpedo_radius_goes_through_its_property():
    from engine.appc.projectiles import Torpedo
    t = Torpedo()
    for s in (1.0, 2.5, 0.0):
        t.SetScale(s)
        out = _assert_same(t, ("ObjectClass", "GetRadius"), s)
        assert out[0] == "value"


def test_a_proximity_check_still_returns_its_own_radius():
    from engine.appc.ai import ProximityCheck
    p = ProximityCheck()
    p.SetRadius(42.0)
    assert ProximityCheck.__dict__["GetRadius"] is not \
        ObjectClass.__dict__["GetRadius"]
    assert p.GetRadius() == 42.0
    assert ObjectClass.GetRadius(p) == oracle.ObjectClass_GetRadius(p)


def test_a_class_shadowing_radius_takes_the_generic_read():
    class Shadow(ObjectClass):
        @property
        def _radius(self):
            return 9.0
    s = Shadow.__new__(Shadow)
    s.__dict__["_radius"] = 1.0  # owned-guard: shadowed by the property
    s.__dict__["_scale"] = 2.0  # owned-guard: no __init__, no row: the dict is the truth
    assert s.GetRadius() == 18.0
    _assert_same(s, ("ObjectClass", "GetRadius"), "shadow")


# ── IsDoingInSystemWarp ─────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", _MODES)
def test_in_system_warp_in_every_mode(mode, monkeypatch):
    def make():
        a, b, c, d = _ship(), _ship(), _ship(), _ship()
        b._insystem_warp_transit = object()
        c.__dict__["_doing_in_system_warp"] = True
        d.__dict__["_doing_in_system_warp"] = 0
        return [a, b, c, d]
    want = [0, 1, 1, 0]
    for o, w in zip(_build(mode, monkeypatch, make), want):
        out = _assert_same(o, ("ShipClass", "IsDoingInSystemWarp"), mode)
        assert out == ("value", "object", w)


def test_in_system_warp_truthiness_is_pythons():
    class Bad:
        def __bool__(self):
            raise ValueError("no truth")
    s = _ship()
    for v in ([], [0], "", Bad()):
        s.__dict__["_doing_in_system_warp"] = v
        _assert_same(s, ("ShipClass", "IsDoingInSystemWarp"), repr(v))


# ── IsCloaked ───────────────────────────────────────────────────────────────

def _cloak(ship, state):
    from engine.appc.subsystems import CloakingSubsystem
    c = CloakingSubsystem("Cloaking Device")
    ship.SetCloakingSubsystem(c)
    c._cloak_state = state
    return c


@pytest.mark.parametrize("mode", _MODES)
def test_is_cloaked_in_every_mode(mode, monkeypatch):
    def make():
        bare = _ship()
        ships = [bare]
        for state in range(4):
            s = _ship()
            _cloak(s, state)
            ships.append(s)
        return ships + [s.GetCloakingSubsystem() for s in ships[1:]]
    objs = _build(mode, monkeypatch, make)
    ships, cloaks = objs[:5], objs[5:]
    for o, w in zip(ships, [0, 0, 0, 1, 0]):
        out = _assert_same(o, ("ShipClass", "IsCloaked"), mode)
        assert out == ("value", "object", w)
    for c, w in zip(cloaks, [0, 0, 1, 0]):
        out = _assert_same(c, ("CloakingSubsystem", "IsCloaked"), mode)
        assert out == ("value", "object", w)


def test_ship_is_cloaked_calls_the_cloaks_method():
    """A cloak whose class overrides IsCloaked: the ship asks it, as the
    body's method call did."""
    from engine.appc.subsystems import CloakingSubsystem

    class Odd(CloakingSubsystem):
        calls = 0

        def IsCloaked(self):
            Odd.calls += 1
            return "yes"
    s = _ship()
    s.SetCloakingSubsystem(Odd("Cloaking Device"))
    assert s.IsCloaked() == 1 and Odd.calls == 1
    _assert_same(s, ("ShipClass", "IsCloaked"), "odd")


def test_a_cloak_constant_shadowed_on_the_instance_is_read():
    s = _ship()
    c = _cloak(s, 2)
    c.__dict__["CLOAK_CLOAKED"] = 3
    _assert_same(c, ("CloakingSubsystem", "IsCloaked"), "shadowed")
    assert c.IsCloaked() == 0
    c.__dict__["CLOAK_CLOAKED"] = 2.0
    assert c.IsCloaked() == 1


# ── patching still steers Python callers; Torpedo keeps its own ─────────────

@pytest.mark.parametrize("key", _GETTERS)
def test_an_assignment_on_the_class_steers_every_caller(key, monkeypatch):
    cls = _classes()[key[0]]
    name = key[1]
    installed = cls.__dict__[name]
    s = _ship() if key[0] != "CloakingSubsystem" else _cloak(_ship(), 2)
    marker = object()
    monkeypatch.setattr(cls, name, lambda self, *a: marker)
    assert getattr(s, name)() is marker
    assert operator.methodcaller(name)(s) is marker
    monkeypatch.undo()
    assert cls.__dict__[name] is installed
    assert _same(_outcome(operator.methodcaller(name), s),
                 _outcome(oracle.ROW_GETTERS[key], s))


def test_torpedo_keeps_its_own_velocity_getter():
    from engine.appc.projectiles import Torpedo
    t = Torpedo()
    assert "GetVelocityTG" in Torpedo.__dict__
    assert type(Torpedo.__dict__["GetVelocityTG"]).__name__ == "function"
    t._velocity = TGPoint3(1.0, 2.0, 3.0)
    v = t.GetVelocityTG()
    assert (v.x, v.y, v.z) == (1.0, 2.0, 3.0)


# ── GetVelocity's argument ──────────────────────────────────────────────────

def test_get_velocity_takes_space_and_ignores_it():
    o = PhysicsObjectClass()
    o.SetVelocity(TGPoint3(1.0, 2.0, 3.0))
    for call in (lambda: o.GetVelocity(), lambda: o.GetVelocity(0),
                 lambda: o.GetVelocity("x"), lambda: o.GetVelocity(space=0)):
        v = call()
        assert (v.x, v.y, v.z) == (1.0, 2.0, 3.0)


@pytest.mark.parametrize("args,kwargs", [((1, 2), {}), ((), {"bad": 1}),
                                         ((1,), {"space": 1}),
                                         ((), {"space": 1, "x": 2})])
def test_get_velocity_rejects_what_the_body_rejected(args, kwargs):
    o = PhysicsObjectClass()
    with pytest.raises(TypeError) as got:
        o.GetVelocity(*args, **kwargs)
    with pytest.raises(TypeError) as want:
        oracle.PhysicsObjectClass_GetVelocity(o, *args, **kwargs)
    assert str(got.value) == str(want.value).replace(
        "PhysicsObjectClass_GetVelocity", "PhysicsObjectClass.GetVelocity")


# ── the owned-read family, kind by kind (Tasks 4-5 reuse it) ────────────────
# Fixed test entries reading `self.<field>` through the C replica of each
# owned descriptor's __get__, checked against the descriptor itself.

def _probe_classes():
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import CloakingSubsystem, ShipSubsystem

    class ShipProbe(ShipClass):
        pass

    class SubProbe(ShipSubsystem):
        pass

    class CloakProbe(CloakingSubsystem):
        pass
    for cls, entries in ((ShipProbe, ("drift", "ang", "acceleration")),
                         (SubProbe, ("condition", "destroyed")),
                         (CloakProbe, ("cloak_state",))):
        for e in entries:
            _h.install_fixed_getter(cls, "probe_" + e, "_test_owned_" + e, "")
    return ShipProbe, SubProbe, CloakProbe


_FIELD = {"drift": "_drift_velocity", "ang": "_current_angular_velocity",
          "acceleration": "_acceleration", "condition": "_condition",
          "destroyed": "_destroyed", "cloak_state": "_cloak_state"}


def _same_read(o, entry, where):
    field = _FIELD[entry]
    want = _outcome(lambda x: getattr(x, field), o)
    got = _outcome(lambda x: getattr(x, "probe_" + entry)(), o)
    assert _same(got, want) or (
        got[:2] == want[:2] == ("value", "object")
        and type(got[2]) is type(want[2]) is tuple
        and [float.hex(v) for v in got[2]] == [float.hex(v) for v in want[2]]), \
        (where, entry, got, want)
    return got


@pytest.mark.parametrize("mode", _MODES)
def test_each_owned_kind_reads_as_its_descriptor(mode, monkeypatch):
    ShipProbe, SubProbe, CloakProbe = _probe_classes()

    def make():
        s0, s1 = ShipProbe(), ShipProbe()
        s1._drift_velocity = TGPoint3(1.0, -0.0, _NAN)
        s1._current_angular_velocity = TGPoint3(0.5, 0.25, -1.0)
        s1._acceleration = (1.0, 2.0, 3.0)
        a, b = SubProbe("A"), SubProbe("B")
        b._condition = 0.125
        b._destroyed = True
        c = CloakProbe("Cloaking Device")
        c._cloak_state = 3
        return [s0, s1, a, b, c]
    objs = _build(mode, monkeypatch, make)
    for o in objs[:2]:
        for e in ("drift", "ang", "acceleration"):
            _same_read(o, e, mode)
    for o in objs[2:4]:
        for e in ("condition", "destroyed"):
            _same_read(o, e, mode)
    _same_read(objs[4], "cloak_state", mode)


def test_an_unset_and_a_state_2_row_point():
    """A point-or-none row: unset reads None (optional) or the descriptor's
    AttributeError (then __getattr__'s); state 2 reads its TypeError."""
    ShipProbe, _sub, _cloak = _probe_classes()

    def make():
        s = ShipProbe()
        s._drift_velocity = None
        h = handle_of(s)
        _h.combat_set_fv(h, nc._fid("_current_angular_velocity"), [])
        t = ShipProbe()
        for f in ("_drift_velocity", "_current_angular_velocity"):
            _h.combat_set_fv(handle_of(t), nc._fid(f),
                             [0.0, 0.0, 0.0, 0.0])
        return [s, t]
    s, t = make()
    assert _same_read(s, "drift", "row") == ("value", "object", None)
    assert _same_read(s, "ang", "row")[:3] == \
        ("raise", AttributeError, "_current_angular_velocity")
    for e in ("drift", "ang"):
        got = _same_read(t, e, "row")
        assert got[:2] == ("raise", TypeError), got


def test_owned_reads_with_a_stale_or_no_handle():
    ShipProbe, SubProbe, _cloak = _probe_classes()
    for nslot in (_stale_handle(), -1):
        s = ShipProbe.__new__(ShipProbe)
        native_set_handle(s, nslot)
        _same_read(s, "drift", repr(nslot))
        _same_read(s, "ang", repr(nslot))
        s.__dict__["_drift_velocity"] = TGPoint3(1.0, 2.0, 3.0)  # owned-guard: fixture
        s.__dict__["_acceleration"] = (4.0, 5.0, 6.0)  # owned-guard: fixture
        for e in ("drift", "acceleration"):
            _same_read(s, e, repr(nslot))
        b = SubProbe.__new__(SubProbe)
        native_set_handle(b, nslot)
        _same_read(b, "condition", repr(nslot))
        b.__dict__["_condition"] = 7  # owned-guard: fixture
        _same_read(b, "condition", repr(nslot))


class _RaisingFlag:
    def __bool__(self):
        raise ZeroDivisionError("the flag's truth was tested")


@pytest.mark.parametrize("flag", ["False", "raising", "deleted"])
def test_the_owned_reads_never_read_the_mirror_flag(flag, monkeypatch):
    """Stage 7a (spec §2.4; our design): an object has a handle only while
    its row is pushed (D1), so neither the descriptor nor its C replica
    tests `native_combat._enabled`. Whatever it holds -- False, a value
    whose truth raises, none at all -- a row-owning object reads its row in
    C (a dict value beside the row, a fixture, never wins) and no Python
    runs."""
    ShipProbe, SubProbe, _cloak = _probe_classes()
    s = ShipProbe()
    s._drift_velocity = TGPoint3(1.0, -0.0, _NAN)
    s._acceleration = (1.0, 2.0, 3.0)
    b = SubProbe("A")
    b._condition = 0.5
    b.__dict__["_condition"] = 7  # owned-guard: a fixture beside the row
    if flag == "False":
        monkeypatch.setattr(nc, "_enabled", False)
    elif flag == "raising":
        monkeypatch.setattr(nc, "_enabled", _RaisingFlag())
    else:
        monkeypatch.delattr(nc, "_enabled")
    got = _same_read(b, "condition", flag)
    assert got[:3] == ("value", "float", float.hex(0.5)), got
    for e in ("drift", "acceleration"):
        _same_read(s, e, flag)

    def calls():
        b.probe_condition(), s.probe_drift(), s.probe_acceleration()
    calls()
    seen = [n for n in _python_calls(calls) if not n.endswith("<locals>.calls")]
    assert seen == [], seen


def test_a_huge_cloak_constant_never_equals_an_int64_state():
    s = _ship()
    c = _cloak(s, -1)
    c.__dict__["CLOAK_CLOAKED"] = 2 ** 64 - 1
    _assert_same(c, ("CloakingSubsystem", "IsCloaked"), "huge")
    assert c.IsCloaked() == 0


# ── the fast path runs no Python ────────────────────────────────────────────

def _python_calls(fn):
    """The Python functions `fn()` called (code names), via sys.setprofile."""
    seen = []

    def prof(frame, event, _arg):
        if event == "call":
            seen.append(frame.f_code.co_qualname)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


@pytest.mark.parametrize("mode", _MODES)
def test_the_getters_run_no_descriptor_code(mode, monkeypatch):
    """On engine objects the replica answers in C in every mode: no owned
    descriptor's __get__ / _off_row runs (only a generic read would run
    one). The cloak's own IsCloaked, which the ship asks, is C too."""
    from engine.appc.ships import ShipClass  # noqa: F401 - imported first

    def make():
        p, s = PhysicsObjectClass(), _ship()
        s._acceleration = (1.0, 2.0, 3.0)
        _cloak(s, 2)
        return [p, s, s.GetCloakingSubsystem()]
    p, s, c = _build(mode, monkeypatch, make)

    def calls():
        for o in (p, s):
            o.GetVelocityTG(), o.GetVelocity(), o.GetAccelerationTG()
            o.GetRadius()
        s.IsDoingInSystemWarp(), s.IsCloaked(), c.IsCloaked()
    calls()     # resolve and warm first
    seen = [n for n in _python_calls(calls) if not n.endswith("<locals>.calls")]
    # The dict-held acceleration (pre-configure, row-less) is built as the
    # body built it, through TGPoint3(a[0], a[1], a[2]); nothing else runs.
    allowed = ["TGPoint3.__init__"] if mode in ("preconfigure", "rowless") \
        else []
    assert seen == allowed, seen
