"""The pose math is C (C runtime phase 2 Task 16): engine/appc/part_pose.py
binds every function to its C body (native/src/host/articulation_native.cc
THE POSE MATH), which must be the deleted Python bit for bit. The frozen
copy is tests/helpers/oracle_part_pose.py; these compare the two on seeded
inputs, every float by its hex, and the exceptions by type.
"""
import math
import random

import pytest

import _dauntless_host as _h

from engine.appc import part_pose
from tests.helpers import oracle_part_pose as oracle

_NAMES = ("euler_to_matrix", "matrix_to_euler", "pose_from6", "pose_to6",
          "apply", "apply_vector", "inverse_apply", "is_identity",
          "hinge_pose", "interpolate", "matrix4_model")


def _hex(v):
    if isinstance(v, float):
        return v.hex()
    if isinstance(v, (tuple, list)):
        return tuple(_hex(x) for x in v)
    return v


def _outcome(fn, *args):
    try:
        return ("ok", _hex(fn(*args)))
    except Exception as e:  # noqa: BLE001  the exception IS the answer
        return ("raise", type(e))


def _rng_pose(rng):
    return oracle.pose_from6(tuple(rng.uniform(-2.0, 2.0) for _ in range(3))
                             + tuple(rng.uniform(-180.0, 180.0)
                                     for _ in range(3)))


def _point(rng):
    return tuple(rng.uniform(-3.0, 3.0) for _ in range(3))


def _cases(seed):
    rng = random.Random(seed)
    p0, p1 = _rng_pose(rng), _rng_pose(rng)
    x = _point(rng)
    angles = (rng.uniform(-720.0, 720.0), rng.choice((90.0, -90.0, 0.0,
                                                      45.0)),
              rng.uniform(-720.0, 720.0))
    axis = rng.choice((_point(rng), (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
    u = rng.choice((rng.uniform(-0.5, 1.5), 0.0, 1.0, 0.5))
    return [
        ("euler_to_matrix", angles),
        ("matrix_to_euler", (oracle.euler_to_matrix(*angles),)),
        ("pose_from6", (x + angles,)),
        ("pose_to6", (p0,)),
        ("apply", (p0, x)),
        ("apply_vector", (p0, x)),
        ("inverse_apply", (p0, x)),
        ("is_identity", (p0,)),
        ("is_identity", (oracle.IDENTITY,)),
        ("is_identity", (((p0[0]), (1e-10, 0.0, -1e-10)), 1e-9)),
        ("hinge_pose", (x, axis, angles[0])),
        ("interpolate", (p0, p1, x, u)),
        ("interpolate", (p0, p0, x, u)),
        ("matrix4_model", (p0, 0.01)),
    ]


def test_every_function_is_the_c_body():
    native = {"pose_from6": "part_pose_from6", "pose_to6": "part_pose_to6"}
    for name in _NAMES:
        assert getattr(part_pose, name) is getattr(
            _h, native.get(name, "part_pose_" + name)), name
    assert not hasattr(part_pose, "_sum") and not hasattr(part_pose, "math")


@pytest.mark.parametrize("seed", range(60))
def test_the_c_math_is_the_python_bit_for_bit(seed):
    for name, args in _cases(seed):
        want = _outcome(getattr(oracle, name), *args)
        got = _outcome(getattr(part_pose, name), *args)
        assert got == want, (seed, name, args)


@pytest.mark.parametrize("name,args", [
    ("euler_to_matrix", (math.inf, 0.0, 0.0)),
    ("pose_from6", ((0.0, 0.0, 0.0, 0.0, -math.inf, 0.0),)),
    ("hinge_pose", ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), math.inf)),
    ("matrix4_model", (oracle.IDENTITY, 0.0)),
    ("euler_to_matrix", ("10", 0.0, "-5.5")),
])
def test_the_raising_inputs_raise_alike(name, args):
    assert _outcome(getattr(part_pose, name), *args) == \
        _outcome(getattr(oracle, name), *args)


def test_gimbal_lock_and_nan_follow_python():
    for ry in (90.0, -90.0):
        R = oracle.euler_to_matrix(12.0, ry, -33.0)
        assert _hex(part_pose.matrix_to_euler(R)) == \
            _hex(oracle.matrix_to_euler(R))
    nan_pose = ((oracle.IDENTITY[0]), (math.nan, 0.0, 0.0))
    assert part_pose.is_identity(nan_pose) is oracle.is_identity(nan_pose)
