"""THE PLANNER VECTORS (C runtime phase 2 Task 15; hygiene Task 2 slice
2.13): the native in-system warp planner (native/src/combat warp_path.h,
through _dauntless_host's bindings) held, BIT FOR BIT, to the answers of the
frozen Python it replaced (tests/helpers/warp_path_oracle.py), recorded in
tests/fixtures/warp_path_vectors.json.gz (family ``warp_path``,
tests/helpers/beam_vectors.py) while the two agreed. The geometries reach
every branch (the straight line, the smooth curve at the comfort and at the
hard margin, a re-plan's pinned curve, the routed planner with and without
an arrival direction, an endpoint inside a body) and the shipped system
maps' region-to-region trips.

Each answer is held as hex: the plan's flags, length and end, points and
tangents sampled at fixed fractions and just outside both ends; line_clear
in its four modes; drop_out at three speeds; the margins. A raise is held by
its type.

Cases: each seeded random loop is a scene of its 700 geometries in the
order the seed draws them (seeds 1, 2, 3; a geometry per tick, stored as
the sha256 of its answers except the first, the last and every 60th:
Ruling H-11); the fixed geometries, the shipped maps and the margins are
answer lists.
"""
import random

import pytest

import _dauntless_host as _h

from tests.helpers import beam_vectors as bv
from tests.helpers import fight_vectors as fv
from tests.helpers import warp_planner_native as wp

_FAMILY = "warp_path"
_FRACTIONS = [i / 32.0 for i in range(33)]


def _oracle():
    """The frozen Python, only while recording."""
    from tests.helpers import warp_path_oracle
    return warp_path_oracle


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


def _geometry_answers(pl, start, end, obs, end_dir=None, start_dir=None):
    """Every answer of planner `pl` (the C, or the frozen Python) for one
    geometry: the plan, line_clear in its four modes, drop_out at three
    speeds."""
    plan = _plan(pl.plan_path, start, end, obs, end_dir=end_dir,
                 start_dir=start_dir)
    lines = [bool(pl.line_clear(start, end, obs, comfort, hold))
             for comfort in (True, False) for hold in (False, True)]
    d = tuple(end[i] - start[i] for i in range(3))
    drops = [_drop(pl.drop_out, start, d, speed, obs)
             for speed in (400.0, 1e4, 1e6)]
    return [plan, lines, drops]


def _kind(answers):
    """The plan's outcome flags (for the coverage check), None for a
    raise."""
    plan = answers[0]
    return None if plan[0] == "raise" else tuple(plan[1])


def _hold_answers(case, geometries):
    """Hold the C's answers for `geometries` [(start, end, obs, end_dir,
    start_dir)] to case `case`; the C's answers, returned."""
    got = [_geometry_answers(wp, *g) for g in geometries]
    want = None
    if bv.recording(_FAMILY):
        want = [_geometry_answers(_oracle(), *g) for g in geometries]
    bv.answers(_FAMILY, case, got, want)
    return got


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
        obs.append(wp.Obstacle(rng.choice("ABCD") + str(i), c,
                               rng.uniform(0.01, span / 5)))
    ed = None if rng.random() < 0.75 else tuple(rng.uniform(-1, 1) for _ in range(3))
    sd = None if rng.random() < 0.6 else tuple(rng.uniform(-1, 1) for _ in range(3))
    return start, end, obs, ed, sd


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_geometries_are_bit_identical(seed):
    rng = random.Random(seed)
    geometries = [_geometry(rng) for _ in range(700)]
    kinds = set()

    def run(pl, seen=None):
        rows = []
        for g in geometries:
            answers = _geometry_answers(pl, *g)
            rows.append(answers)
            if seen is not None:
                seen.add(_kind(answers))
        trace = fv.Trace()
        trace.per_tick("geometry", rows, first=0)
        return trace

    bv.hold(_FAMILY, bv.case_name(), lambda: run(wp, kinds),
            (lambda: run(_oracle())) if bv.recording(_FAMILY) else None,
            digested=True)
    # Coverage (the C's own answers): the straight line, the comfortable
    # curve, the curve at the hard margin and the routed planner (an
    # arrival direction dropped).
    assert (True, True, False, True, False) in kinds          # straight
    assert (True, True, False, True, True) in kinds           # comfort curve
    assert (True, True, False, False, True) in kinds          # hard curve
    assert (True, False, False, False, False) in kinds        # routed, end_dir dropped


def test_fixed_geometries_are_bit_identical():
    O = wp.Obstacle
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
        # No smooth curve at either margin and no arrival direction: the
        # routed planner (found by search over the C planner; slice 2.13).
        ((0, 0, 0), (100000, 0, 0),
         [O("A", (33000.0, 22000.0, 0.0), 24000.0),
          O("B", (70000.0, -7000.0, 0.0), 29000.0)], None, None),
    ]
    got = _hold_answers(bv.case_name(), cases)
    # The routed geometry is routed, not curved (the C's own answer).
    assert _kind(got[-1]) == (True, True, False, False, False)


@pytest.mark.parametrize("system", ["Ona", "Vesuvi", "TauCeti", "Prendel"])
def test_the_shipped_maps_are_bit_identical(system):
    from engine.systems import resolve
    m = resolve.map_of(system)
    obs = [wp.Obstacle(b.name, tuple(float(c) for c in b.position_gu),
                       float(b.radius_gu)) for b in m.bodies]
    anchors = [tuple(float(c) for c in r.anchor_gu) for r in m.regions]
    geometries = []
    for a in anchors:
        for b in anchors:
            if a != b:
                geometries.append((a, b, obs, None, None))
                geometries.append((a, b, obs, None, (1.0, 0.5, 0.0)))
    assert geometries
    _hold_answers(bv.case_name(), geometries)


def _margin_answers(pl, heading, lookahead):
    out = []
    for r in (0.1, 100.0, 1800.0, 4000.0, 8000.0, 10000.0, 40000.0):
        out.append(pl.clearance_gu(r).hex())
        out.append(pl.comfort_gu(r).hex())
        for near in (r * 0.5, r * 1.5, r * 50.0):
            for comfort in (False, True):
                k = pl.keep_out_gu(r, near, comfort)
                out.append(None if k is None else k.hex())
    for length in (0.0, 1000.0, 20000.0, 200000.0, 5e6):
        out.append(pl.set_course_speed(length).hex())
    out.append(float(heading).hex())
    out.append(float(lookahead).hex())
    return out


def test_the_margins_and_speed_are_identical():
    got = _margin_answers(wp, _h.WARP_HEADING_DASH_GUPS, _h.WARP_DROP_LOOKAHEAD_S)
    want = None
    if bv.recording(_FAMILY):
        o = _oracle()
        want = _margin_answers(o, o.HEADING_DASH_GUPS, o.DROP_LOOKAHEAD_S)
    bv.answers(_FAMILY, bv.case_name(), got, want)
