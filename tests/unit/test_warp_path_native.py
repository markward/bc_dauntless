"""THE PLANNER DIFFERENTIAL (C runtime phase 2 Task 15): the native
in-system warp planner (native/src/combat warp_path.h, through
_dauntless_host's bindings) against the frozen Python it replaced
(tests/helpers/warp_path_oracle.py), BIT FOR BIT, on seeded random
geometries that reach every branch (the straight line, the smooth curve at
the comfort and at the hard margin, a re-plan's pinned curve, the routed
planner with and without an arrival direction, an endpoint inside a body)
and on the shipped system maps' region-to-region trips.

Each answer is compared as hex: the plan's flags, length and end, points
and tangents sampled at fixed fractions and just outside both ends;
line_clear in its four modes; drop_out at three speeds; the margins. A
raise is compared by its type.
"""
import random

import pytest

import _dauntless_host as _h

from tests.helpers import warp_path_oracle as oracle

_FRACTIONS = [i / 32.0 for i in range(33)]


def _hx(v):
    return tuple(c.hex() for c in v)


def _answers(p):
    L = p.length_gu
    return (L.hex(), [bool(p.clearance_kept), bool(p.end_dir_honoured),
                      bool(p.enters_body), bool(p.comfort_kept), bool(p.smooth)],
            _hx(p.end),
            [_hx(p.point_at(f * L)) for f in _FRACTIONS],
            [_hx(p.tangent_at(f * L)) for f in _FRACTIONS],
            [_hx(p.point_at(s)) for s in (-1.0, 0.0, L, L + 5.0)],
            [_hx(p.tangent_at(s)) for s in (-1.0, L + 5.0)])


def _plan(plan, *args, **kw):
    try:
        return _answers(plan(*args, **kw))
    except Exception as e:  # noqa: BLE001 - the raise IS the answer
        return ("raise", type(e).__name__)


def _drop(fn, start, d, speed, obs):
    got = fn(start, d, speed, obs, lambda o: o.radius_gu * 2.5)
    return None if got is None else _hx(got)


def _compare(start, end, obs, end_dir=None, start_dir=None):
    """Every answer of both planners for one geometry; the outcome's flags
    (for the coverage check)."""
    a = _plan(oracle.plan_path, start, end, obs, end_dir=end_dir,
              start_dir=start_dir)
    b = _plan(_h.warp_plan_path, start, end, obs, end_dir=end_dir,
              start_dir=start_dir)
    assert a == b, (start, end, obs, end_dir, start_dir)
    for comfort in (True, False):
        for hold in (False, True):
            assert oracle.line_clear(start, end, obs, comfort, hold) == \
                _h.warp_line_clear(start, end, obs, comfort, hold), \
                (start, end, obs, comfort, hold)
    d = tuple(end[i] - start[i] for i in range(3))
    for speed in (400.0, 1e4, 1e6):
        assert _drop(oracle.drop_out, start, d, speed, obs) == \
            _drop(_h.warp_drop_out, start, d, speed, obs), (start, d, speed, obs)
    return None if a[0] == "raise" else tuple(a[1])


def _geometry(rng):
    span = rng.choice([1.0, 100.0, 5e4, 2e5])

    def pt():
        return tuple(rng.uniform(-span, span) * (1 if rng.random() < 0.8 else 0)
                     for _ in range(3))
    start, end = pt(), pt()
    if rng.random() < 0.3:
        end = (start[0], start[1] + rng.uniform(-span, span),
               start[2] + (0 if rng.random() < 0.7 else rng.uniform(-span, span) / 5))
    obs = []
    for i in range(rng.randint(0, 5)):
        t = rng.random()
        c = tuple(start[j] + (end[j] - start[j]) * t
                  + rng.uniform(-span, span) * rng.choice([0.0, 0.02, 0.1, 0.5])
                  for j in range(3))
        obs.append(oracle.Obstacle(rng.choice("ABCD") + str(i), c,
                                   rng.uniform(0.01, span / 5)))
    ed = None if rng.random() < 0.75 else tuple(rng.uniform(-1, 1) for _ in range(3))
    sd = None if rng.random() < 0.6 else tuple(rng.uniform(-1, 1) for _ in range(3))
    return start, end, obs, ed, sd


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_geometries_are_bit_identical(seed):
    rng = random.Random(seed)
    kinds = set()
    for _ in range(700):
        start, end, obs, ed, sd = _geometry(rng)
        kinds.add(_compare(start, end, obs, end_dir=ed, start_dir=sd))
    # Coverage: the straight line, the comfortable curve, the curve at the
    # hard margin and the routed planner (an arrival direction dropped).
    assert (True, True, False, True, False) in kinds          # straight
    assert (True, True, False, True, True) in kinds           # comfort curve
    assert (True, True, False, False, True) in kinds          # hard curve
    assert (True, False, False, False, False) in kinds        # routed, end_dir dropped


def test_fixed_geometries_are_bit_identical():
    O = oracle.Obstacle
    cases = [
        ((0, 0, 0), (0, 80000, 0), [O("A", (0, 40000, 0), 4000)], (1, 0, 0), None),
        ((0, 0, 0), (0, 80000, 0), [], (0, 0, 1), None),
        ((0, 0, 0), (0, 80000, 0), [O("A", (0, 40000, 0), 4000)], None, (1, 1, 0)),
        ((0, 0, 0), (0, 50000, 0), [O("A", (0, 0, 0), 3000), O("B", (0, 25000, 0), 3000)],
         None, None),
        ((0, 0, 0), (0, 50000, 0), [O("A", (0, 50500, 0), 2000)], None, None),
        ((5, 5, 5), (5, 5, 5), [], None, None),
        ((0, 0, 0), (0, 0, 60000), [O("A", (0, 0, 30000), 3000)], None, None),
        ((0, 0, 0), (0, 100000, 0),
         [O("B0", (1621.082676963781, 49430.341639084436, 0.0), 8000.0),
          O("B1", (-7074.203216704473, 69242.86644830492, 0.0), 3000.0),
          O("B2", (3270.885870112694, 64312.87018046922, 0.0), 8000.0),
          O("B3", (2383.7260076979337, 83666.9633415476, 0.0), 8000.0)], None, None),
    ]
    for start, end, obs, ed, sd in cases:
        _compare(start, end, obs, end_dir=ed, start_dir=sd)


@pytest.mark.parametrize("system", ["Ona", "Vesuvi", "TauCeti", "Prendel"])
def test_the_shipped_maps_are_bit_identical(system):
    from engine.systems import resolve
    m = resolve.map_of(system)
    obs = [oracle.Obstacle(b.name, tuple(float(c) for c in b.position_gu),
                           float(b.radius_gu)) for b in m.bodies]
    anchors = [tuple(float(c) for c in r.anchor_gu) for r in m.regions]
    for a in anchors:
        for b in anchors:
            if a != b:
                _compare(a, b, obs)
                _compare(a, b, obs, start_dir=(1.0, 0.5, 0.0))


def test_the_margins_and_speed_are_identical():
    for r in (0.1, 100.0, 1800.0, 4000.0, 8000.0, 10000.0, 40000.0):
        assert oracle.clearance_gu(r).hex() == _h.warp_clearance_gu(r).hex()
        assert oracle.comfort_gu(r).hex() == _h.warp_comfort_gu(r).hex()
        for near in (r * 0.5, r * 1.5, r * 50.0):
            for comfort in (False, True):
                a = oracle.keep_out_gu(r, near, comfort)
                b = _h.warp_keep_out_gu(r, near, comfort)
                assert (a is None and b is None) or a.hex() == b.hex()
    for length in (0.0, 1000.0, 20000.0, 200000.0, 5e6):
        assert oracle.set_course_speed(length).hex() == \
            _h.warp_set_course_speed(length).hex()
    assert _h.WARP_HEADING_DASH_GUPS == oracle.HEADING_DASH_GUPS
    assert _h.WARP_DROP_LOOKAHEAD_S == oracle.DROP_LOOKAHEAD_S
