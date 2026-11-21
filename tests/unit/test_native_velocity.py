"""GetVelocityTG / GetVelocity copy the velocity natively (phase 6 AI part 3,
task 3): same values, type, errors as `TGPoint3(v.x, v.y, v.z)`, and a fresh
object on every call. Since Stage 3c (Task 5) `_velocity` is owned by the
C++ mirror row (native_combat.OwnedPoint): with a row it is the row's,
built as a TGPoint3 in C++; only a row-less object holds an arbitrary
value in its __dict__ for the copy to convert."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import struct

import pytest

_h = pytest.importorskip("_dauntless_host")

from engine.appc import native_combat as nc
from engine.appc import objects, projectiles
from engine.appc.math import TGPoint3
from engine.appc.objects import PhysicsObjectClass


def _bits(p):
    return tuple(struct.pack("<d", v) for v in (p.x, p.y, p.z))


def _old(v):
    return TGPoint3(v.x, v.y, v.z)


def _phys(v):
    """A ROW-LESS PhysicsObjectClass (built without __init__, so it never
    registered a mirror row) whose `_velocity` is the plain attribute `v`:
    the only place a value that is not an exact TGPoint3 can be held."""
    o = PhysicsObjectClass.__new__(PhysicsObjectClass)
    o.__dict__["_velocity"] = v  # owned-guard: a row-less or handed-back value, or a test fixture
    return o


@pytest.mark.parametrize("name", ["GetVelocityTG", "GetVelocity"])
def test_velocity_copy_equals_the_old_body(name):
    for vel in [(1.5, -2.25, 3e-9), (0.0, -0.0, 1e300), (float("inf"), 1.0, 2.0)]:
        o = _phys(TGPoint3(*vel))
        new = getattr(o, name)()
        assert type(new) is TGPoint3
        assert _bits(new) == _bits(_old(o._velocity))
    # a vector written by kernel M: into the row, which owns it
    nc.reset()
    nc.configure({})
    try:
        o = PhysicsObjectClass()
        _h.combat_set_fv(handle_of(o), nc._fid("_velocity"),
                         [4.0, 5.0, 6.0])
        assert "_velocity" not in o.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
        new = getattr(o, name)()
        assert (new.x, new.y, new.z) == (4.0, 5.0, 6.0)
    finally:
        nc.reset()


@pytest.mark.parametrize("name", ["GetVelocityTG", "GetVelocity"])
def test_non_float_components_coerce_like_float(name):
    v = TGPoint3(0.0, 0.0, 0.0)
    v.x, v.y, v.z = 3, True, "2.5"
    new = getattr(_phys(v), name)()
    assert (new.x, new.y, new.z) == (3.0, 1.0, 2.5)
    assert all(type(c) is float for c in (new.x, new.y, new.z))
    v.z = "nope"
    with pytest.raises(ValueError) as old:
        _old(v)
    with pytest.raises(ValueError) as got:
        getattr(_phys(v), name)()
    assert str(got.value) == str(old.value)


@pytest.mark.parametrize("name", ["GetVelocityTG", "GetVelocity"])
def test_velocity_is_a_fresh_object(name):
    o = _phys(TGPoint3(1.0, 2.0, 3.0))
    a, b = getattr(o, name)(), getattr(o, name)()
    assert a is not b and a is not o._velocity
    a.Subtract(TGPoint3(1.0, 1.0, 1.0))
    assert (o._velocity.x, o._velocity.y, o._velocity.z) == (1.0, 2.0, 3.0)
    assert b.x == 1.0


@pytest.mark.parametrize("name", ["GetVelocityTG", "GetVelocity"])
def test_a_non_point_velocity_behaves_like_the_old_body(name):
    class P:
        x, y, z = 1, 2.5, False
    new = getattr(_phys(P()), name)()
    assert type(new) is TGPoint3 and (new.x, new.y, new.z) == (1.0, 2.5, 0.0)

    class NoZ:
        x, y = 1.0, 2.0
    with pytest.raises(AttributeError) as old:
        _old(NoZ())
    with pytest.raises(AttributeError) as got:
        getattr(_phys(NoZ()), name)()
    assert str(got.value) == str(old.value)

    class Sub(TGPoint3):
        __slots__ = ()
    s = Sub(7.0, 8.0, 9.0)
    new = getattr(_phys(s), name)()
    assert type(new) is TGPoint3 and (new.x, new.y, new.z) == (7.0, 8.0, 9.0)


def test_torpedo_velocity_copy():
    t = projectiles.Torpedo()
    t._velocity = TGPoint3(1.0, 2.0, 3.0)
    a = t.GetVelocityTG()
    assert type(a) is TGPoint3 and (a.x, a.y, a.z) == (1.0, 2.0, 3.0)
    assert a is not t.GetVelocityTG() and a is not t._velocity
    a.Subtract(TGPoint3(1.0, 1.0, 1.0))
    assert t._velocity.x == 1.0


@pytest.mark.parametrize("fn", [PhysicsObjectClass.GetVelocityTG,
                                PhysicsObjectClass.GetVelocity,
                                projectiles.Torpedo.GetVelocityTG])
def test_copy_is_native(monkeypatch, fn):
    assert hasattr(_h, "point_copy")
    is_torp = fn is projectiles.Torpedo.GetVelocityTG
    owner = projectiles.Torpedo() if is_torp else PhysicsObjectClass()
    owner._velocity = TGPoint3(1.0, 2.0, 3.0)

    def boom(*a, **k):
        raise AssertionError("went through TGPoint3.__init__")
    monkeypatch.setattr(TGPoint3, "__init__", boom)
    p = fn(owner)
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)


def test_a_patched_objects_point_copy_is_not_followed(monkeypatch):
    """PhysicsObjectClass.GetVelocityTG / GetVelocity are C method
    descriptors (Stage 4b Task 3): they hold the host's own point_copy (the
    same binary, so it cannot be stale against them), and a patch of
    objects._point_copy no longer steers them (the Appc contract)."""
    def missing(p):
        raise AssertionError("the getter called the patched _point_copy")
    monkeypatch.setattr(objects, "_point_copy", missing)
    for name in ("GetVelocityTG", "GetVelocity"):
        p = getattr(_phys(TGPoint3(1.0, 2.0, 3.0)), name)()
        assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)
