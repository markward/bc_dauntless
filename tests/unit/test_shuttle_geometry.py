"""The shuttle service's geometry helpers are C (C runtime phase 2 T19b S7a;
native/src/host/shuttle_native.h) and must be bit-identical with the
deleted Python: `_distance`'s `x ** 2` / `** 0.5` (CPython's float_pow:
libm pow, which clang would otherwise fold into a multiply / a sqrt that
can differ by an ulp), `_radial`'s dot products and `_turned`'s
`math.atan2(math.sqrt(sum(...)), sum(...))` (3.11's left-to-right float
sum). The oracles below are the deleted Python bodies, verbatim."""
import math
import random

import pytest

import _dauntless_host as _h
from engine.systems import shuttle_service as ss


# ── the deleted Python (engine/systems/shuttle_service.py before S7a) ──────

def _distance(a, b) -> float:
    pa, pb = a.GetWorldLocation(), b.GetWorldLocation()
    return ((pa.x - pb.x) ** 2 + (pa.y - pb.y) ** 2
            + (pa.z - pb.z) ** 2) ** 0.5


def _radial(ship, dock):
    a, b, rot = ship.GetWorldLocation(), dock.GetWorldLocation(), \
        dock.GetWorldRotation()
    d = (a.x - b.x, a.y - b.y, a.z - b.z)
    return tuple(d[0] * c.x + d[1] * c.y + d[2] * c.z
                 for c in (rot.GetCol(0), rot.GetCol(1), rot.GetCol(2)))


def _turned(a, b) -> float:
    cross = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
             a[0] * b[1] - a[1] * b[0])
    return math.atan2(math.sqrt(sum(c * c for c in cross)),
                      sum(x * y for x, y in zip(a, b)))


# ── plain doubles (no App class on the MRO: call_native's attribute path) ──

class _P:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Rot:
    def __init__(self, cols):
        self._cols = cols

    def GetCol(self, i):
        return self._cols[i]


class _Obj:
    def __init__(self, loc, rot=None):
        self._loc, self._rot = loc, rot

    def GetWorldLocation(self):
        return self._loc

    def GetWorldRotation(self):
        return self._rot


def _num(rng):
    kind = rng.random()
    if kind < 0.4:
        return rng.uniform(-5000.0, 5000.0)
    if kind < 0.8:
        return math.copysign(math.ldexp(rng.random(), rng.randint(-30, 30)),
                             rng.random() - 0.5)
    return float(rng.randint(-300, 300))


def _point(rng):
    return _P(_num(rng), _num(rng), _num(rng))


@pytest.mark.parametrize("seed", range(4))
def test_distance_is_the_pythons_bit_for_bit(seed):
    rng = random.Random(seed)
    for _ in range(5000):
        a, b = _Obj(_point(rng)), _Obj(_point(rng))
        assert ss._distance(a, b) == _distance(a, b)


def test_distance_of_one_point_is_zero_and_nan_stays_nan():
    p = _Obj(_P(1.5, -2.0, 3.25))
    assert ss._distance(p, p) == 0.0
    q = _Obj(_P(float("nan"), 0.0, 0.0))
    assert math.isnan(ss._distance(p, q))


@pytest.mark.parametrize("seed", range(4))
def test_radial_is_the_pythons_bit_for_bit(seed):
    rng = random.Random(100 + seed)
    for _ in range(3000):
        rot = _Rot([_point(rng), _point(rng), _point(rng)])
        ship, dock = _Obj(_point(rng)), _Obj(_point(rng), rot)
        got = _h.shuttle_radial(ship, dock)
        assert type(got) is tuple and got == _radial(ship, dock)


@pytest.mark.parametrize("seed", range(4))
def test_turned_is_the_pythons_bit_for_bit(seed):
    rng = random.Random(200 + seed)
    for _ in range(5000):
        a = (_num(rng), _num(rng), _num(rng))
        b = (_num(rng), _num(rng), _num(rng))
        assert _h.shuttle_turned(a, b) == _turned(a, b)
    # Unit directions a small turn apart: the CircleObject case.
    for _ in range(2000):
        t = rng.uniform(-math.pi, math.pi)
        dt = rng.uniform(-0.05, 0.05)
        a = (math.cos(t), math.sin(t), rng.uniform(-0.2, 0.2))
        b = (math.cos(t + dt), math.sin(t + dt), a[2] + rng.uniform(-1e-3, 1e-3))
        assert _h.shuttle_turned(a, b) == _turned(a, b)
