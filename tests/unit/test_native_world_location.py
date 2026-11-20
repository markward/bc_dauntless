"""GetWorldLocation / GetTranslate build their point natively (phase 6 AI
part 3, task 2): same values, same type, same errors as the old body.

Since Stage 4b (Task 2) both are C method descriptors that always read the
native transform store: the old PythonTransformStore branch is deleted
(spec 2026-11-15-native-app-stage4b-store-getters-design.md §2.3), so a
patched objects.get_store no longer steers them. The full differential
against the frozen bodies is tests/unit/test_stage4b_store_getters.py."""
import random
import struct

import pytest

_h = pytest.importorskip("_dauntless_host")

from engine.appc import objects
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass
from engine.appc.transform_store import (
    NativeTransformStore, StaleHandleError, get_store)


def _native_only():
    if type(get_store()) is not NativeTransformStore:
        pytest.skip("native transform store not active")


def _bits(p):
    return tuple(struct.pack("<d", v) for v in (p.x, p.y, p.z))


def _old_body(obj):
    x, y, z = get_store().get_position(*obj._xform)
    return TGPoint3(x, y, z)


@pytest.mark.parametrize("name", ["GetWorldLocation", "GetTranslate"])
def test_world_location_values_and_type_match_the_old_body(name):
    _native_only()
    rng = random.Random(7)
    objs = []
    for _ in range(50):
        o = ObjectClass()
        o.SetTranslateXYZ(rng.uniform(-1e6, 1e6), rng.uniform(-1, 1) * 1e-9,
                          rng.choice([0.0, -0.0, rng.uniform(-5, 5)]))
        objs.append(o)
    for o in objs:
        new, old = getattr(o, name)(), _old_body(o)
        assert type(new) is TGPoint3
        assert all(type(v) is float for v in (new.x, new.y, new.z))
        assert [float.hex(v) for v in (new.x, new.y, new.z)] == \
               [float.hex(v) for v in (old.x, old.y, old.z)]
        assert _bits(new) == _bits(old)


@pytest.mark.parametrize("name", ["GetWorldLocation", "GetTranslate"])
def test_a_stale_handle_raises_the_same_error(name):
    _native_only()
    o = ObjectClass()
    with pytest.raises(StaleHandleError) as old:
        get_store().get_position(o._xform[0], o._xform[1] + 1)
    o._xform = (o._xform[0], o._xform[1] + 1)
    with pytest.raises(StaleHandleError) as new:
        getattr(o, name)()
    assert type(new.value) is type(old.value)
    assert str(new.value) == str(old.value)
    assert type(new.value.__cause__) is type(old.value.__cause__)
    assert str(new.value.__cause__) == str(old.value.__cause__)


def test_a_patched_objects_get_store_is_not_followed(monkeypatch):
    """Stage 4b: the getter reads the native store regardless (the Python
    store branch and its get_store lookup are gone)."""
    class Fake:
        def get_position(self, i, g):
            return (4.0, 5.0, 6.0)
    o = ObjectClass()
    o.SetTranslateXYZ(1.0, 2.0, 3.0)
    monkeypatch.setattr(objects, "get_store", lambda: Fake())
    for name in ("GetWorldLocation", "GetTranslate"):
        p = getattr(o, name)()
        assert type(p) is TGPoint3 and (p.x, p.y, p.z) == (1.0, 2.0, 3.0)


def test_fresh_point_each_call():
    o = ObjectClass()
    o.SetTranslateXYZ(1.0, 2.0, 3.0)
    for name in ("GetWorldLocation", "GetTranslate"):
        a, b = getattr(o, name)(), getattr(o, name)()
        assert a is not b
        a.x = 99.0
        assert getattr(o, name)().x == 1.0 and b.x == 1.0


@pytest.mark.parametrize("name", ["GetWorldLocation", "GetTranslate"])
def test_the_native_store_path_builds_the_point_natively(monkeypatch, name):
    _native_only()
    assert hasattr(_h, "transform_point")

    def boom(self, i, g):
        raise AssertionError("went through get_position")
    monkeypatch.setattr(NativeTransformStore, "get_position", boom)
    o = ObjectClass()
    o.SetTranslateXYZ(1.0, 2.0, 3.0)
    p = getattr(o, name)()
    assert type(p) is TGPoint3 and (p.x, p.y, p.z) == (1.0, 2.0, 3.0)


def test_an_unregistered_point_class_is_not_a_stale_handle():
    """A fresh process with no TGPoint3 registered: a LIVE handle's point
    raises SystemError, never the RuntimeError a stale handle gets.

    Since Stage 11+12 Task A2 (store_offmain.h, ruling 6) transform_alloc
    reads native_combat._MAIN_IDENT, importing engine.appc.native_combat,
    which imports engine.appc.math and so registers TGPoint3. The process
    therefore names its own thread the main one through a bare stand-in
    module (all the alloc reads), and checks the point class was never
    imported before the read."""
    import subprocess
    import sys
    import os
    code = (
        "import sys, threading, types\n"
        "nc = types.ModuleType('engine.appc.native_combat')\n"
        "nc._MAIN_IDENT = threading.get_ident()\n"
        "sys.modules['engine.appc.native_combat'] = nc\n"
        "import _dauntless_host as h\n"
        "i, g = h.transform_alloc()\n"
        "assert 'engine.appc.math' not in sys.modules\n"
        "try:\n"
        "    h.transform_point(i, g)\n"
        "except RuntimeError as e:\n"
        "    print('RuntimeError', e)\n"
        "except BaseException as e:\n"
        "    print(type(e).__name__)\n")
    env = dict(os.environ, PYTHONPATH=os.path.dirname(_h.__file__))
    out = subprocess.run([sys.executable, "-c", code], env=env,
                         capture_output=True, text=True).stdout
    assert out.startswith("SystemError"), out


@pytest.mark.parametrize("name", ["GetWorldLocation", "GetTranslate"])
@pytest.mark.parametrize("bad", [-1, 2 ** 32, 2 ** 32 + 5, 2 ** 70])
def test_out_of_range_handles_match_the_old_path(name, bad):
    _native_only()
    o = ObjectClass()
    for xform in ((bad, o._xform[1]), (o._xform[0], bad)):
        with pytest.raises(StaleHandleError) as old:
            get_store().get_position(*xform)
        o._xform = xform
        with pytest.raises(StaleHandleError) as new:
            getattr(o, name)()
        assert type(new.value.__cause__) is type(old.value.__cause__) is TypeError


@pytest.mark.parametrize("name", ["GetWorldLocation", "GetTranslate"])
@pytest.mark.parametrize("bad", [None, 5])
def test_a_malformed_xform_is_a_typeerror_not_a_stale_handle(name, bad):
    """The unpack of `_xform` is outside the stale-handle `try`: a malformed
    value raises what `*bad` raises, never StaleHandleError."""
    _native_only()
    o = ObjectClass()
    o._xform = bad
    with pytest.raises(TypeError) as got:
        getattr(o, name)()
    assert not isinstance(got.value, StaleHandleError)
