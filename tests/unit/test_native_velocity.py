"""GetVelocityTG / GetVelocity copy the velocity natively (phase 6 AI part 3,
task 3): same values, type, errors as `TGPoint3(v.x, v.y, v.z)`, and a fresh
object on every call. Since C runtime phase 2 Task 8 the velocity is a
member of the object's NATIVE RECORD (native/src/host/objects_native.h:
three doubles, the row's or the parked record's), so no object holds an
arbitrary value for the copy to convert: the dict-held-value tests of the
descriptor era (a non-float component, a non-point object, a TGPoint3
subclass) are retired with the descriptor; the same inputs are pinned
through the C SetVelocity instead (checkpoint A sweep A4, m21)."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import struct

import pytest

_h = pytest.importorskip("_dauntless_host")

from engine.appc import native_combat as nc
from engine.appc import objects, projectiles
from engine.appc.math import TGPoint3
from engine.appc.objects import PhysicsObjectClass
from tests.helpers import obj_members  # noqa: E402


def _bits(p):
    return tuple(struct.pack("<d", v) for v in (p.x, p.y, p.z))


def _old(v):
    return TGPoint3(v.x, v.y, v.z)


def _phys(v):
    """A PhysicsObjectClass built without __init__ (a ROW-LESS one: no
    mirror row; its parked record holds the velocity, C runtime phase 2
    Task 8) whose velocity is `v`'s three floats."""
    o = PhysicsObjectClass.__new__(PhysicsObjectClass)
    obj_members.put(o, _velocity=v)
    return o


@pytest.mark.parametrize("name", ["GetVelocityTG", "GetVelocity"])
def test_velocity_copy_equals_the_old_body(name):
    for vel in [(1.5, -2.25, 3e-9), (0.0, -0.0, 1e300), (float("inf"), 1.0, 2.0)]:
        o = _phys(TGPoint3(*vel))
        new = getattr(o, name)()
        assert type(new) is TGPoint3
        assert _bits(new) == _bits(_old(obj_members.get(o, "_velocity")))
    # a vector written by kernel M: into the row, which owns it
    nc.reset()
    nc.configure({})
    try:
        o = PhysicsObjectClass()
        _h.combat_set_fv(handle_of(o), nc._fid("_velocity"),
                         [4.0, 5.0, 6.0])
        assert "_velocity" not in o.__dict__  # owned-guard: the record owns it
        new = getattr(o, name)()
        assert (new.x, new.y, new.z) == (4.0, 5.0, 6.0)
    finally:
        nc.reset()


@pytest.mark.parametrize("name", ["GetVelocityTG", "GetVelocity"])
def test_velocity_is_a_fresh_object(name):
    o = _phys(TGPoint3(1.0, 2.0, 3.0))
    a, b = getattr(o, name)(), getattr(o, name)()
    assert a is not b and a is not obj_members.get(o, "_velocity")
    a.Subtract(TGPoint3(1.0, 1.0, 1.0))
    assert (obj_members.get(o, "_velocity").x, obj_members.get(o, "_velocity").y, obj_members.get(o, "_velocity").z) == (1.0, 2.0, 3.0)
    assert b.x == 1.0


# ── SetVelocity's conversion (checkpoint A sweep A4, m21) ─────────────────
# The descriptor era's non-float and non-point cases, through the C setter
# (objects_native.cc set_velocity: the components read as .x / .y / .z, each
# float()ed) into the record, read back by both getters.

@pytest.mark.parametrize("name", ["GetVelocityTG", "GetVelocity"])
def test_set_velocity_coerces_each_component_like_float(name):
    o = PhysicsObjectClass()
    v = TGPoint3(0.0, 0.0, 0.0)
    v.x, v.y, v.z = 3, True, "2.5"
    o.SetVelocity(v)
    new = getattr(o, name)()
    assert (new.x, new.y, new.z) == (3.0, 1.0, 2.5)
    assert all(type(c) is float for c in (new.x, new.y, new.z))


@pytest.mark.parametrize("name", ["GetVelocityTG", "GetVelocity"])
def test_set_velocity_takes_a_duck_point_and_a_point_subclass(name):
    class Duck:
        x, y, z = 1, 2.5, False

    class Sub(TGPoint3):
        __slots__ = ()
    o = PhysicsObjectClass()
    o.SetVelocity(Duck())
    new = getattr(o, name)()
    assert type(new) is TGPoint3 and (new.x, new.y, new.z) == (1.0, 2.5, 0.0)
    o.SetVelocity(Sub(7.0, 8.0, 9.0))
    new = getattr(o, name)()
    assert type(new) is TGPoint3 and (new.x, new.y, new.z) == (7.0, 8.0, 9.0)


class _NoZ:
    x, y = 1.0, 2.0


@pytest.mark.parametrize("bad, err", [
    (_NoZ(), AttributeError), ((1.0, 2.0, 3.0), AttributeError),
    (None, AttributeError), ("nope", ValueError)],
    ids=["no-z", "tuple", "None", "component-str"])
def test_set_velocity_refuses_what_float_or_the_point_read_refuses(bad, err):
    """A duck missing a component or a non-point raises the attribute
    read's AttributeError; a component float() refuses raises its
    ValueError. The velocity is unchanged either way."""
    o = PhysicsObjectClass()
    o.SetVelocity(TGPoint3(1.0, 2.0, 3.0))
    if bad == "nope":
        bad = TGPoint3(0.0, 0.0, 0.0)
        bad.z = "nope"
    with pytest.raises(err):
        o.SetVelocity(bad)
    p = o.GetVelocityTG()
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)


def test_torpedo_velocity_copy():
    t = projectiles.Torpedo()
    obj_members.put(t, _velocity=TGPoint3(1.0, 2.0, 3.0))
    a = t.GetVelocityTG()
    assert type(a) is TGPoint3 and (a.x, a.y, a.z) == (1.0, 2.0, 3.0)
    assert a is not t.GetVelocityTG() and a is not _sm.get(t, '_velocity')
    a.Subtract(TGPoint3(1.0, 1.0, 1.0))
    assert _sm.get(t, '_velocity').x == 1.0


@pytest.mark.parametrize("fn", [PhysicsObjectClass.GetVelocityTG,
                                PhysicsObjectClass.GetVelocity,
                                projectiles.Torpedo.GetVelocityTG])
def test_copy_is_native(monkeypatch, fn):
    assert hasattr(_h, "point_copy")
    is_torp = fn is projectiles.Torpedo.GetVelocityTG
    owner = projectiles.Torpedo() if is_torp else PhysicsObjectClass()
    obj_members.put(owner, _velocity=TGPoint3(1.0, 2.0, 3.0))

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
