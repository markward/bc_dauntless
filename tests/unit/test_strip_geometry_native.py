"""ShipSubsystem's strip geometry against its frozen Python's recorded answers
(T20 slice 20-Z2 A6; the frozen copy, tests/helpers/oracle_strip_geometry.py,
is deleted by hygiene slice 2.5: its answers to these seeded inputs are this
file's cases of tests/fixtures/weapon_geometry_vectors.json.gz).

`_strip_emit_position(target)` (the point on a phaser strip a beam leaves
from) and `_emitter_world_position()` (THE MOUNT) are compared with the
frozen copies BY float.hex() over real ships with randomised poses, mounts,
strip lengths (zero, negative, NaN, -0.0 included), arcs (reversed and full
ones included) and targets (the centre itself, a NaN one, a bank with no
ship): distinct values every case, so a dropped or swapped term shows. The
frozen copy takes its mount from the frozen Python mount, never the C one
it checks (Ruling T20-36 item 2).
"""
import math
import random

import pytest

from engine.appc.math import TGMatrix3, TGPoint3
from tests.helpers import sub_members as _sm
from tests.unit.test_native_beam_geometry import (  # noqa: F401 (fixtures)
    NAN, SEED, _hx, _mount_random, _place, _switch, world)

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_strip_geometry_native.py::"
    "test_the_strip_and_the_mount_are_the_recorded_ones":
        "test_strip_geometry_native.py::"
        "test_the_strip_and_the_mount_are_the_frozen_python",
})

CASES = 1500

# ── The frozen oracle's answers, recorded (hygiene slice 2.5) ──────────────
# Each `_want("<name>")` is the deleted frozen oracle's answer to that call,
# recorded (92038ae6f, at 31ce25623): the next one this test's case of
# tests/fixtures/weapon_geometry_vectors.json.gz holds (tests/helpers/beam_vectors.py
# Wants); the C answer is held to it by the test's own assertion.

_WANTS = []


@pytest.fixture(autouse=True)
def _oracle_answers(request):
    from tests.helpers import beam_vectors as bv
    from tests.helpers import contract_vectors as cv
    # Closed only if the test passed (a failed one said why: one
    # report; a skipped or xfailed one asked an unknown part).
    yield from cv.stream(request, _WANTS, bv.Wants("weapon_geometry"))


def _want(label, fn=None):
    return _WANTS[-1](label, fn)



def _cases(w, rng):
    banks = w.phasers + w.vorcha_banks + w.warbird_banks
    for i in range(CASES):
        _place(rng, w.galaxy)
        _place(rng, w.vorcha)
        _place(rng, w.warbird)
        bank = rng.choice(banks)
        _mount_random(rng, bank)
        mode = i % 12
        _sm.put(bank, _length={
            1: 0.0, 2: -1.5, 3: NAN, 4: -0.0,
        }.get(mode, rng.uniform(0.0, 6.0)))
        lo, hi = sorted((rng.uniform(-3.5, 3.5), rng.uniform(-3.5, 3.5)))
        if mode == 5:                    # reversed authored width
            lo, hi = hi, lo
        if mode == 6:
            lo, hi = -math.pi, math.pi
        _sm.put(bank, _arc_width_lo=lo)
        _sm.put(bank, _arc_width_hi=hi)
        centre = _want("_emitter_world_position")
        tw = TGPoint3(*(rng.uniform(-2000.0, 2000.0) for _ in range(3)))
        if mode == 7:                    # exactly the centre
            tw = TGPoint3(centre.x, centre.y, centre.z)
        elif mode == 8:                  # a NaN target
            tw = TGPoint3(NAN, 1.0, 2.0)
        yield mode, bank, tw


def test_the_strip_and_the_mount_are_the_recorded_ones(world):
    w, rng = world, random.Random(SEED + 7)
    seen = set()
    for mode, bank, tw in _cases(w, rng):
        if mode == 9:                    # no ship: the centre comes back
            parent = _sm.get(bank, '_parent_ship')
            sub_parent = _sm.get(bank, '_parent_subsystem')
            _sm.put(bank, _parent_ship=None)
            _sm.put(bank, _parent_subsystem=None)
        try:
            got = bank._strip_emit_position(tw)
            want = _want("_strip_emit_position")
            got_mount = bank._emitter_world_position()
            want_mount = _want("_emitter_world_position")
        finally:
            if mode == 9:
                _sm.put(bank, _parent_ship=parent)
                _sm.put(bank, _parent_subsystem=sub_parent)
        assert type(got) is TGPoint3 and type(got_mount) is TGPoint3
        assert _hx(got) == _hx(want), mode
        assert _hx(got_mount) == _hx(want_mount), mode
        seen.add((mode, _hx(got) != _hx(got_mount)))
    # Not vacuous: strips that move the point off the mount, and the early
    # returns (no length, no ship) that answer the mount itself.
    assert (0, True) in seen and (1, False) in seen and (9, False) in seen


def test_a_fresh_point_every_call(world):
    """Each call answers a NEW TGPoint3 (the deleted body built one, or
    handed back the mount's fresh one): a caller may mutate it."""
    bank = world.phasers[0]
    _sm.put(bank, _length=2.0)
    world.galaxy.SetMatrixRotation(TGMatrix3())
    tw = TGPoint3(10.0, 20.0, 30.0)
    a, b = bank._strip_emit_position(tw), bank._strip_emit_position(tw)
    assert a is not b and _hx(a) == _hx(b)
    _sm.put(bank, _length=0.0)
    a, b = bank._strip_emit_position(tw), bank._strip_emit_position(tw)
    assert a is not b and _hx(a) == _hx(b)


def test_a_zero_length_strip_answers_the_mount_itself(world):
    """Length 0 (or -0.0) returns the mount ITSELF, never mount + emit * 0
    (review X m-5): a -0.0 mount component stays -0.0 (-0.0 + 0.0 would be
    +0.0), as the frozen Python's early return gives."""
    w = world
    bank = w.phasers[0]
    w.galaxy.SetTranslateXYZ(-0.0, 5.0, -0.0)
    w.galaxy.SetMatrixRotation(TGMatrix3())
    _sm.put(bank, _position=TGPoint3(-0.0, -1.0, -0.0))
    _sm.put(bank, _arc_width_lo=-1.0)
    _sm.put(bank, _arc_width_hi=1.0)
    tw = TGPoint3(10.0, 20.0, 30.0)
    for length in (0.0, -0.0):
        _sm.put(bank, _length=length)
        got = bank._strip_emit_position(tw)
        want = _want("_strip_emit_position")
        assert _hx(got) == _hx(want), length
        assert "-" in _hx(got)[0], _hx(got)       # the -0.0 kept
