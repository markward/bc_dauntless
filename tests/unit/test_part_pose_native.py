"""The pose math is C (C runtime phase 2 Task 16): engine/appc/part_pose.py
binds every function to its C body (native/src/host/articulation_native.cc
THE POSE MATH), which must be the deleted Python bit for bit. The deleted
Python's answers (its frozen copy, oracle_part_pose.py, deleted in hygiene
slice 2.9) are recorded in tests/fixtures/part_pose_vectors.json.gz (at
bb7b0bd9b; tests/helpers/beam_vectors.py): these hold the C to them on the
same seeded inputs (60 seeds, each its own case, 14 outcomes a seed), every
float by its hex, and the exceptions by type name.
"""
import math
import random

import pytest

import _dauntless_host as _h

from engine.appc import part_pose
from tests.helpers import beam_vectors as bv

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_part_pose_native.py::test_gimbal_lock_and_nan_hold_their_recording":
        "test_part_pose_native.py::test_gimbal_lock_and_nan_follow_python",
    "test_part_pose_native.py::"
    "test_the_c_math_is_the_recorded_math_bit_for_bit":
        "test_part_pose_native.py::test_the_c_math_is_the_python_bit_for_bit",
})

_NAMES = ("euler_to_matrix", "pose_from6", "pose_to6",
          "apply", "apply_vector", "inverse_apply", "is_identity",
          "hinge_pose", "interpolate", "matrix4_model")


def _fn(name):
    """The function a case names: part_pose's, or the binding of one with
    no Python name (matrix_to_euler)."""
    if name == "matrix_to_euler":
        return _h.part_pose_matrix_to_euler
    return getattr(part_pose, name)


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
        return ("raise", type(e).__name__)


def _hold(got):
    """Hold the C outcomes `got` to this test's recorded case (the deleted
    Python's outcomes on the same inputs)."""
    bv.answers("part_pose", bv.case_name(), got)


def _rng_pose(rng):
    return part_pose.pose_from6(tuple(rng.uniform(-2.0, 2.0) for _ in range(3))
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
        ("matrix_to_euler", (part_pose.euler_to_matrix(*angles),)),
        ("pose_from6", (x + angles,)),
        ("pose_to6", (p0,)),
        ("apply", (p0, x)),
        ("apply_vector", (p0, x)),
        ("inverse_apply", (p0, x)),
        ("is_identity", (p0,)),
        ("is_identity", (part_pose.IDENTITY,)),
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
def test_the_c_math_is_the_recorded_math_bit_for_bit(seed):
    _hold([_outcome(_fn(name), *args) for name, args in _cases(seed)])


@pytest.mark.parametrize("name,args", [
    ("euler_to_matrix", (math.inf, 0.0, 0.0)),
    ("pose_from6", ((0.0, 0.0, 0.0, 0.0, -math.inf, 0.0),)),
    ("hinge_pose", ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), math.inf)),
    ("matrix4_model", (part_pose.IDENTITY, 0.0)),
    ("euler_to_matrix", ("10", 0.0, "-5.5")),
])
def test_the_raising_inputs_raise_alike(name, args):
    _hold([_outcome(_fn(name), *args)])


def test_gimbal_lock_and_nan_hold_their_recording():
    rots = [part_pose.euler_to_matrix(12.0, ry, -33.0) for ry in (90.0, -90.0)]
    nan_pose = ((part_pose.IDENTITY[0]), (math.nan, 0.0, 0.0))
    _hold([_hex(_h.part_pose_matrix_to_euler(R)) for R in rots]
          + [part_pose.is_identity(nan_pose)])
