"""THE PLAN and THE DEBRIS are C (C runtime phase 2 Task 12 slice 4b;
native/src/host/rocks_native.h): the deleted Python breakup plan and debris
specs, with their crc32-seeded private generators, held bit for bit to the
answers of the frozen oracle tests/helpers/oracle_rocks.py, recorded as
tests/fixtures/rock_plan_vectors.json.gz (one stream per test,
tests/helpers/answer_stream.py; C runtime phase 2 hygiene slice 2.12)."""
import pytest

import _dauntless_host as _h

from engine.rocks import breakup, death
from engine.rocks import minor_dials as md
from tests.helpers import oracle_rocks as oracle
from tests.helpers import answer_stream as ans


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "rock_plan", "plan")

_NAMES = ["Asteroid %d" % i for i in range(60)] + [
    "", "Rock", "Asteroid 9 - Remnant", "Field Rock 00A1", "Größe",
    "Haven-3", "x" * 40]
_RADII = [0.0, 0.05, 0.3, 0.6, 0.9, 1.2, 2.0, 3.7, 5.0, 7.44, 12.0, 40.0]


def _h_(v):
    return float(v).hex() if isinstance(v, float) else v


def _enc_piece(p):
    return (_h_(p.radius_gu), tuple(_h_(x) for x in p.offset), _h_(p.v_ratio),
            p.tier, p.rank, type(p) is breakup.PieceSpec)


def _enc_debris(out):
    return [(tuple(_h_(x) for x in d["offset"]), tuple(_h_(x) for x in d["v0"]),
             _h_(d["radius"]), d["seed"], list(d)) for d in out]


def test_the_module_names_are_the_c_bindings():
    assert breakup.plan is _h.rock_breakup_plan
    assert death.debris_specs is _h.rock_debris_specs
    assert death._strip_inward is _h.rock_strip_inward
    for gone in ("_rng", "_tier", "_small_radii", "_unit", "_spread_unit"):
        assert not hasattr(breakup, gone), gone
    for gone in ("_crc", "_sub"):
        assert not hasattr(death, gone), gone
    for k, v in _h.ROCK_BREAKUP.items():
        assert getattr(breakup, k) == v, k


@pytest.mark.parametrize("generation", [0, 1, 2])
def test_the_plan_is_the_deleted_pythons(generation):
    n = 0
    for name in _NAMES:
        for r in _RADII:
            got = [_enc_piece(p) for p in breakup.plan(name, r, generation)]
            ans.hold("plan", got, lambda: [_enc_piece(p) for p in
                                           oracle.plan(name, r, generation)],
                     where=(name, r, generation))
            n += len(got)
    assert n > 1000


def test_the_plan_takes_its_arguments_as_python_did():
    a = breakup.plan(parent_name="Rock", parent_radius_gu=5.0, generation=1)
    ans.hold("plan by keyword", [_enc_piece(p) for p in a], lambda: [
        _enc_piece(p) for p in oracle.plan("Rock", 5.0, generation=1)])
    ans.hold("plan of ints", [_enc_piece(p) for p in breakup.plan(7, 2)],
             lambda: [_enc_piece(p) for p in oracle.plan(7, 2)])
    with pytest.raises(TypeError):
        breakup.plan("Rock")
    with pytest.raises(TypeError):
        breakup.plan("Rock", 1.0, gen=1)


@pytest.mark.parametrize("centre", [None, (3.0, -2.0, 1.0), (0.0, 0.0, 0.0)])
def test_the_debris_is_the_deleted_pythons(centre):
    for name in _NAMES[::3]:
        for r in (0.6, 2.0, 7.44, 12.0):
            pieces = breakup.plan(name, r, 1)
            at = [(0.1 * i, -0.2 * i, 0.05) for i in range(len(pieces))]
            vels = [(0.8, 0.1 * i, -0.3) for i in range(len(pieces))]
            args = (name, pieces, at, (0.5, 1.0, -1.0), (0.2, 0.0, 0.1), vels, r)
            got = death.debris_specs(*args, centre=centre)
            assert type(got) is tuple
            ans.hold("debris", _enc_debris(got), lambda: _enc_debris(
                oracle.debris_specs(*args, centre=centre)), where=(name, r))


def test_the_debris_reads_its_dials_at_use(monkeypatch):
    pieces = breakup.plan("Rock", 7.44, 1)
    at = [(0.0, 0.0, 0.0)] * len(pieces)
    args = ("Rock", pieces, at, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), at, 7.44)
    stock = _enc_debris(death.debris_specs(*args))
    for dial, v in (("debris_gravel_per_gu", 2.5), ("max_debris_per_death", 3),
                    ("max_debris_per_death", -2), ("debris_gravel_r_min_gu", 0.2),
                    ("debris_gravel_r_max_gu", 0.25)):
        monkeypatch.setitem(md._dials, dial, v)
        got = _enc_debris(death.debris_specs(*args))
        ans.hold("debris, %s = %r" % (dial, v), got,
                 lambda: _enc_debris(oracle.debris_specs(*args)), where=dial)
        assert got != stock, dial        # the dial is read at this call


def test_the_debris_leaves_the_builtins_module_alone():
    """THE DEBRIS's sort key is a C function (Task 12 fix round 1): it
    compiles no source per call, and so (unlike PyRun_String with the
    builtins dict as globals, which the first version ran on every call)
    never inserts `__builtins__` into the builtins module."""
    import builtins
    ns = vars(builtins)
    had = "__builtins__" in ns
    saved = ns.pop("__builtins__", None)
    try:
        pieces = breakup.plan("Rock", 7.44, 1)
        at = [(0.0, 0.0, 0.0)] * len(pieces)
        out = death.debris_specs("Rock", pieces, at, (0.0, 0.0, 0.0),
                                 (0.0, 0.0, 0.0), at, 7.44)
        assert len(out) > 1          # the sort ran on a real list
        assert "__builtins__" not in ns
    finally:
        if had:
            ns["__builtins__"] = saved
        else:
            ns.pop("__builtins__", None)


def test_strip_inward_is_the_deleted_pythons():
    cases = [((1.0, 0.0, 0.0), (0.0, 0.0, 0.0), (5.0, 0.0, 0.0)),
             ((-1.0, 0.0, 0.0), (0.0, 0.0, 0.0), (5.0, 0.0, 0.0)),
             ((0.3, 0.7, -0.2), (1.0, 1.0, 1.0), (1.0, 1.0, 1.0)),
             ((0.3, 0.7, -0.2), (1.0, 2.0, 3.0), (4.0, -1.0, 2.5)),
             # A distance whose libm `** 0.5` and sqrt differ by one ulp
             # (T20 slice 20-Xa; 20-R3b concern 5, Ruling CPA-67): the C
             # must take Python's `** 0.5`, never a sqrt fold.
             ((0.029, -1.871, -1.906), (0.0, 0.0, 0.0),
              (-34.36, -21.007, 1.161))]
    for vel, at, centre in cases:
        got = death._strip_inward(vel, at, centre)

        def want(vel=vel, at=at, centre=centre):
            w = oracle._strip_inward(vel, at, centre)
            return (w is vel, [x.hex() for x in w])
        ans.hold("strip inward", (got is vel, [x.hex() for x in got]), want,
                 where=(vel, at, centre))
