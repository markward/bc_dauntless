"""The native TGMatrix3 constructor (native App layer Stage 4b, Task 1).

`make_matrix(const double m[9])` (geometry_type_bindings.cc) is the twin of
`make_point`: it builds a TGMatrix3 with its nine slots written directly
(no __init__ runs), row-major m00..m22, bit-identical to `TGMatrix3()` +
`set_from_tuple`. `matrix_register` checks the class layout once, as
`point_register` does for TGPoint3, and refuses any other. Spec
docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-design.md
§2.1. `_h.matrix_make(*nine)` is its test entry.
"""
import gc
import math
import struct
import weakref

import pytest

import _dauntless_host as _h

from engine.appc.math import TGMatrix3

_NAMES = ("m00", "m01", "m02", "m10", "m11", "m12", "m20", "m21", "m22")

VALUES = [
    (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0),
    (0.1, -0.2, 0.3, 1e-320, -1e-320, 1.7976931348623157e308, -2.5, 0.0, 1.0),
    (-0.0, 0.0, -0.0, 0.0, -0.0, 0.0, -0.0, 0.0, -0.0),
    (math.nan, -math.nan, math.inf, -math.inf, math.nan, 0.0, -math.inf,
     math.inf, -0.0),
]


def _bits(v):
    return struct.pack("<d", v)


def _reference(nine):
    m = TGMatrix3()
    m.set_from_tuple(nine)
    return m


@pytest.mark.parametrize("nine", VALUES)
def test_make_matrix_equals_the_python_constructor(nine):
    native = _h.matrix_make(*nine)
    ref = _reference(nine)
    assert type(native) is TGMatrix3
    for name in _NAMES:
        n, r = getattr(native, name), getattr(ref, name)
        assert type(n) is float
        assert float.hex(n) == float.hex(r)
        assert _bits(n) == _bits(r)
    assert not hasattr(native, "__dict__")


def test_make_matrix_is_row_major():
    m = _h.matrix_make(*(float(i) for i in range(9)))
    assert m.as_tuple() == tuple(float(i) for i in range(9))
    assert (m.m01, m.m10, m.m22) == (1.0, 3.0, 8.0)


def test_make_matrix_returns_fresh_floats_and_objects():
    a = _h.matrix_make(*range(9))
    b = _h.matrix_make(*range(9))
    assert a is not b
    assert a.m01 is not b.m01
    a.m11 = 99.0
    assert b.m11 == 4.0
    assert a.GetCol(1).y == 99.0


def test_make_matrix_is_garbage_collectable_like_the_python_one():
    m = _h.matrix_make(*range(9))
    with pytest.raises(TypeError):
        weakref.ref(m)          # TGMatrix3 has no __weakref__ slot
    assert gc.is_tracked(m) == gc.is_tracked(TGMatrix3())


def _bad_classes():
    class WrongNames:
        __slots__ = ("a", "b", "c", "d", "e", "f", "g", "h", "i")

        def __init__(self):
            pass

    class WrongOrder:
        __slots__ = ("m01", "m00", "m02", "m10", "m11", "m12", "m20", "m21",
                     "m22")

    class Short:
        __slots__ = _NAMES[:8]

    class Extra:
        __slots__ = _NAMES + ("w",)

    class WithDict:
        __slots__ = _NAMES + ("__dict__",)

    class WithWeakref:
        __slots__ = _NAMES + ("__weakref__",)

    class NoSlots:
        pass

    class OwnNew:
        __slots__ = _NAMES

        def __new__(cls, *a):
            return object.__new__(cls)

    class Sub(TGMatrix3):
        __slots__ = ()

    return [WrongNames, WrongOrder, Short, Extra, WithDict, WithWeakref,
            NoSlots, OwnNew, Sub]


@pytest.mark.parametrize("bad", _bad_classes(), ids=lambda c: c.__name__)
def test_register_rejects_a_class_with_another_layout(bad):
    with pytest.raises(ValueError, match="matrix_register: "):
        _h.matrix_register(bad)
    # The registered class is unchanged.
    assert type(_h.matrix_make(*range(9))) is TGMatrix3


def test_register_rejects_a_non_class():
    with pytest.raises(ValueError, match="matrix_register: not a class"):
        _h.matrix_register(object())


# ── a stale or missing host fails engine.appc.math's import, loudly ─────────
#
# Final review M-7 (the 4a sweep of dead ImportError fallbacks): the host is
# mandatory, so math.py registers TGPoint3 / TGMatrix3 unconditionally. A
# stale binary without one of its registration bindings, or no binary at
# all, is an error at import, never a silent skip that surfaces later as a
# RuntimeError from the first native point or rotation getter (CLAUDE.md:
# a stale build is a loud AttributeError).

_STALE_PROBE = """
    import sys, types
    import _dauntless_host as real
    missing = %r
    if missing is None:
        sys.modules["_dauntless_host"] = None
    else:
        stub = types.ModuleType("_dauntless_host")
        for k, v in vars(real).items():
            if k not in (missing, "__name__", "__spec__", "__loader__"):
                setattr(stub, k, v)
        sys.modules["_dauntless_host"] = stub
    try:
        import engine.appc.math
    except (AttributeError, ImportError) as e:
        print("LOUD", type(e).__name__, e)
    else:
        print("SILENT")
"""


@pytest.mark.parametrize("missing", [None, "point_register", "matrix_register",
                                     "relpos_register_vectors"])
def test_a_stale_or_missing_host_fails_the_import(missing):
    import os
    import subprocess
    import sys
    import textwrap
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    r = subprocess.run([sys.executable, "-c",
                        textwrap.dedent(_STALE_PROBE % (missing,))],
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]
    assert r.stdout.startswith("LOUD"), (r.stdout, r.stderr[-3000:])
    if missing is not None:
        assert missing in r.stdout, r.stdout
