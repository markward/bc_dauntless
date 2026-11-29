"""Stage 4b Task 3: the row and dict App getters are C method descriptors.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.3 and §3. ``ObjectClass.GetRadius``,
``PhysicsObjectClass.GetVelocity`` / ``GetVelocityTG`` /
``GetAccelerationTG``, ``ShipClass.IsDoingInSystemWarp`` / ``IsCloaked`` and
``CloakingSubsystem.IsCloaked`` are fixed-function C getters
(native/src/host/methods/*.def, ``c_getters.install``). Their
Python bodies are deleted; the frozen copies' (tests/helpers/
oracle_app_getters.py ``ROW_GETTERS``) outcomes are recorded in
tests/fixtures/getter_vectors.json.gz (tests/helpers/answer_stream.py).

The differential, in four modes: configured; pre-configure (built before
the first configure(), so no row yet and their owned values sit in
``__dict__``: Stage 7a D1); row-less (the forget-row helper); deferred (built
before configure(), then configured: configure() gave them rows and moved
the owned values into them). Since Stage 7a no mode switches the mirror off
with a live row: that state no longer exists. A result is compared by type
and value for an object (an int, None) and by ``float.hex`` and bit pattern
for a float or a point's slots; an error by type, message, cause, context
type, suppression and the AttributeError ``name`` / ``obj`` that LOAD_ATTR
attaches.
"""
from tests.helpers import sub_members as _sm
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
from tests.helpers import answer_stream as ans
from tests.helpers import oracle_app_getters as oracle
from tests.helpers.rowless import forget_row
from tests.unit.test_stage4a_getter_differential import (
    _definer, _engine_classes, _import_engine, _recorded_classes)
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members

_GETTERS = (("ObjectClass", "GetRadius"),
            ("PhysicsObjectClass", "GetVelocity"),
            ("PhysicsObjectClass", "GetVelocityTG"),
            ("PhysicsObjectClass", "GetAccelerationTG"),
            ("ShipClass", "IsDoingInSystemWarp"),
            ("ShipClass", "IsCloaked"),
            ("CloakingSubsystem", "IsCloaked"))
_NAN = float("nan")
_MODES = ("configured", "preconfigure", "rowless", "deferred")


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen bodies' recorded outcomes, one stream per test."""
    yield from ans.stream(request, "getter", "getter")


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


def _py(key, obj):
    """The frozen body's outcome (recording only)."""
    return lambda: _outcome(oracle.ROW_GETTERS[key], obj)


def _assert_same(obj, key, where):
    """The C getter's outcome, three ways, is the frozen body's recorded
    one (an object by type and value: canonical); the method call's raw
    outcome is returned."""
    _cls, name = key
    py = ans.want("%s.%s" % key, _py(key, obj))
    for how, call in (("method", operator.methodcaller(name)),
                      ("bound", lambda o: getattr(o, name)()),
                      ("unbound", lambda o: getattr(type(o), name)(o))):
        c = _outcome(call, obj)
        assert ans.canon(c) == py, (where, key, how, c, py)
        if how == "method":
            got = c
    return got


# ── the table ───────────────────────────────────────────────────────────────

def test_the_fixed_table_lists_the_seven_row_getters():
    rows = {(q, m): reads for q, m, reads, _doc in c_getters.table()}
    for cls_name, name in _GETTERS:
        assert rows.get((cls_name, name)) == "fixed:%s.%s" % (cls_name, name)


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
        for cls in _recorded_classes(owner):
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
            # The record's write (PhysicsObjectClass's: a ship's own
            # SetVelocity also reseeds the motion law, and refuses a ship
            # with no native record, ruling T14-1).
            PhysicsObjectClass.SetVelocity(o, TGPoint3(*vel))
        return [p, s]
    for o in _build(mode, monkeypatch, make):
        # The native record holds it (C runtime phase 2 Task 8): the row, or
        # the parked record while the object has none.
        assert "_velocity" not in o.__dict__  # owned-guard: the record owns it
        assert _h.object_members(o)["row"] is (mode in ("configured",
                                                         "deferred"))
        for name in ("GetVelocityTG", "GetVelocity"):
            out = _assert_same(o, ("PhysicsObjectClass", name), (mode, vel))
            assert out[1] == "point"


def test_a_never_set_velocity_row_reads_the_rows_zeros():
    """`_velocity` is not a point-or-none field: a row always holds a point
    (zeros until written), so a row whose velocity was never set reads
    (0, 0, 0). (Its `_velocity_state` 2 case went with the generic row
    writer, T20 slice 20-G5b: no writer makes state 2.) The unset case of a
    point-or-none field is the owned-read tests below."""
    def make():
        o = PhysicsObjectClass.__new__(PhysicsObjectClass)
        o.__dict__["_obj_id"] = -12345  # what register reads (GetObjID)
        nc.register(o, "Object")        # a row, its _velocity never set
        return [o]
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
        ship_members.put(s, _acceleration=acc)
        return [p, s]
    for o in _build(mode, monkeypatch, make):
        out = _assert_same(o, ("PhysicsObjectClass", "GetAccelerationTG"),
                           (mode, acc))
        assert out[1] == "point", out


def test_acceleration_is_the_records_and_never_an_instance_attribute():
    """T20 slice 20-M2: the commanded acceleration is the native record's
    member (a ship's is the motion law's; any other physics object's is
    unset and reads zeros). A value in the instance dict -- once the
    row-less copy, and a non-ship's own attribute -- is not consulted."""
    for a in ([1, 2, 3], {0: 1.0, 1: 2.0, 2: 3.0}, (1.0, 2.0), "abc", 7):
        p = PhysicsObjectClass()
        p.__dict__["_acceleration"] = a
        out = p.GetAccelerationTG()
        assert (out.x, out.y, out.z) == (0.0, 0.0, 0.0), a
        s = _ship()
        ship_members.put(s, _acceleration=(1.0, 2.0, 3.0))
        s.__dict__["_acceleration"] = a
        out = s.GetAccelerationTG()
        assert (out.x, out.y, out.z) == (1.0, 2.0, 3.0), a
        assert _h.combat_ai_fire_read_acceleration(s) == (1.0, 2.0, 3.0)
        assert _h.combat_ai_fire_read_acceleration(p) == (0.0, 0.0, 0.0)


# ── GetRadius ───────────────────────────────────────────────────────────────

_RADII = (1.5, 0.0, -2.0, _NAN, math.inf, 5, True)
_SCALES = (2.0, 1.0, 0.0, -0.0, -3.0, _NAN, math.inf, -math.inf, 5e-324, 3,
           0, -1)


@pytest.mark.parametrize("mode", _MODES)
def test_radius_in_every_mode(mode, monkeypatch):
    from engine.appc.planet import Planet
    from engine.appc.ships import ShipClass

    def rock():
        r = ShipClass()
        _h._test_set_rock(r, True)
        return r

    def make():
        out = []
        for r in _RADII:
            for s in _SCALES:
                for cls in (ObjectClass, PhysicsObjectClass):
                    o = cls()
                    _v = r, s
                    obj_members.put(o, _radius=_v[0])
                    obj_members.put(o, _scale=_v[1])
                    out.append(o)
        out += [_ship(), Planet(90.0), rock()]
        return out
    for o in _build(mode, monkeypatch, make):
        r = _h.object_members(o)["_radius"]
        out = _assert_same(o, ("ObjectClass", "GetRadius"),
                           (mode, r, _h.object_members(o)["_scale"]))
        # The record holds a double (C runtime phase 2 Task 8): an int radius
        # comes back as its float in every mode.
        if out[1] == "object":
            assert type(out[2]) is float, out


def test_an_int_radius_with_no_scale_is_the_rows_float():
    """Owned since Stage 7b Task 3: the row holds a double (spec §8.1); a
    row-less object's dict keeps the int it was given."""
    o = ObjectClass()
    big = 10 ** 30
    _v = big, 0.0
    obj_members.put(o, _radius=_v[0])
    obj_members.put(o, _scale=_v[1])
    assert type(o.GetRadius()) is float and o.GetRadius() == float(big)
    obj_members.put(o, _scale=2.0)
    assert o.GetRadius() == float(big) * 2.0
    forget_row(o)       # parked: the record's double still (Task 8)
    _v = big, 0.0
    obj_members.put(o, _radius=_v[0])
    obj_members.put(o, _scale=_v[1])
    assert o.GetRadius() == float(big)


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
    ans.hold("ObjectClass.GetRadius", ObjectClass.GetRadius(p),
             lambda: oracle.ObjectClass_GetRadius(p))


# ── IsDoingInSystemWarp ─────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", _MODES)
def test_in_system_warp_in_every_mode(mode, monkeypatch):
    def make():
        a, b, c, d = _ship(), _ship(), _ship(), _ship()
        # A live flight: the native travel keeps it in the instance dict
        # (C runtime phase 2 Task 15), set here directly because these modes
        # include ships with no native record (whose flight writers refuse:
        # ruling T14-1) and the getter is what is under test.
        import _dauntless_host as _th
        b.__dict__["_insystem_warp_flight"] = _th.WarpFlight()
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
    if handle_of(ship) is None:
        # Before configure() a ship has no native record and its slot
        # setters refuse (C runtime phase 2 Task 13, ruling T14-1): the
        # attach written as the bridge's owned descriptor holds it.
        c.SetParentShip(ship)
        ship_members.put(ship, _cloaking_subsystem=c)
    else:
        ship.SetCloakingSubsystem(c)
    _sm.put(c, _cloak_state=state)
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


def test_ship_is_cloaked_asks_the_cloaks_c_function():
    """A cloak whose class overrides IsCloaked: the ship (native code) asks
    the C function, never the override (C runtime phase 2 Task 9,
    programme spec §3.2); a Python caller sees the override."""
    from engine.appc.subsystems import CloakingSubsystem

    class Odd(CloakingSubsystem):
        calls = 0

        def IsCloaked(self):
            Odd.calls += 1
            return "yes"
    s = _ship()
    odd = Odd("Cloaking Device")
    s.SetCloakingSubsystem(odd)
    assert s.IsCloaked() == 0 and Odd.calls == 0
    assert odd.IsCloaked() == "yes" and Odd.calls == 1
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
    ans.hold("%s.%s" % key, _outcome(operator.methodcaller(name), s),
             _py(key, s))


def test_torpedo_keeps_its_own_velocity_getter():
    """A Torpedo's GetVelocityTG is its own (the torpedo record's velocity,
    a C method since C runtime phase 2 Task 11c: torpedoes_native.h), not
    PhysicsObjectClass's."""
    from engine.appc.projectiles import Torpedo
    t = Torpedo()
    assert "GetVelocityTG" in Torpedo.__dict__
    assert type(Torpedo.__dict__["GetVelocityTG"]).__name__ == "method_descriptor"
    obj_members.put(t, _velocity=TGPoint3(1.0, 2.0, 3.0))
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

    def body_message():
        with pytest.raises(TypeError) as want:
            oracle.PhysicsObjectClass_GetVelocity(o, *args, **kwargs)
        return str(want.value)
    want = ans.want("GetVelocity TypeError", body_message)
    assert str(got.value) == want.replace(
        "PhysicsObjectClass_GetVelocity", "PhysicsObjectClass.GetVelocity")


# (The owned-read family's probes over ShipClass's drift, body rate and
# acceleration -- test entries reading `self.<field>` through the C replica
# of each owned descriptor's __get__ -- left with T20 slice 20-M2: those are
# the ship's native record's members, no descriptor and no replica. Their
# reads, kind by kind, unset and unrepresentable, with and without a row, are
# tests/unit/test_ship_members.py's. The last replica, kRef over the warp
# engine's `_placement`, left with T20 slice 20-WE: tests/unit/
# test_warp_engine_native.py and test_subsystems_native.py's parked warp
# engines cover the placement read.)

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
        ship_members.put(s, _acceleration=(1.0, 2.0, 3.0))
        return [p, s, _cloak(s, 2)]
    p, s, c = _build(mode, monkeypatch, make)

    def calls():
        for o in (p, s):
            o.GetVelocityTG(), o.GetVelocity(), o.GetAccelerationTG()
            o.GetRadius()
        s.IsDoingInSystemWarp(), s.IsCloaked(), c.IsCloaked()
    calls()     # resolve and warm first
    seen = [n for n in _python_calls(calls) if not n.endswith("<locals>.calls")]
    # The acceleration is the record's member in every mode (the parked
    # record with no row; T20 slice 20-M2): no Python runs at all.
    assert seen == [], seen
