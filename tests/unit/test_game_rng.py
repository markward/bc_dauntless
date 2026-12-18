"""The one C game generator (C runtime phase 2, Task 4; spec
docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§6 and §10 "C RNG algorithm").

``App.g_kSystemWrapper.GetRandomNumber`` draws from ONE C stream
(native/src/host/game_rng.{h,cc}): CPython's MT19937 with Python 3.11's
seeding, ``_randbelow`` through ``getrandbits`` and ``randrange`` /
``uniform`` / ``gauss`` / ``choice`` exactly as CPython 3.11, so its own
sequence for a seed is bit-identical to ``random.Random(seed)``. Every
engine draw in code that moves joins that stream (r0 §D.2): the death
cascade's rolls, a damaging blast's hull point, a debris chunk's spin,
RandomAI's pick, ``RandomOrientation`` and the native FireScript pick.

Pinned here: the generator against CPython (seeds x n, the float draws,
seeding by every type ``Random.seed`` takes), GetRandomNumber's own rules
(n <= 0, float n, the presentation scope), the state accessor, and that
every moved draw site takes the C stream and leaves the module ``random``
alone.
"""
import random
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import presentation_rng as prng
from tests.helpers import ai_fields

SEEDS = (0, 1, 12345, 2 ** 40 + 7)
NS = (1, 2, 7, 100, 2 ** 31 + 3)


# ── The generator against CPython ───────────────────────────────────────────

@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("n", NS)
def test_get_random_number_is_cpython_randrange(seed, n):
    ref = random.Random(seed)
    App.g_kSystemWrapper.SetRandomSeed(seed)
    got = [App.g_kSystemWrapper.GetRandomNumber(n) for _ in range(1000)]
    assert got == [ref.randrange(n) for _ in range(1000)]


@pytest.mark.parametrize("seed", SEEDS)
def test_rng_seed_and_randrange_are_cpython(seed):
    ref = random.Random(seed)
    _h.rng_seed(seed)
    for n in (1, 3, 2 ** 32, 2 ** 33 + 1, 2 ** 63 - 1, 5):
        assert [_h.rng_randrange(n) for _ in range(200)] == \
            [ref.randrange(n) for _ in range(200)]


def test_uniform_gauss_and_choice_are_cpython_interleaved():
    """The float draws round as Python's (the C file is built without
    contracted multiply-add) and gauss's cached second value is shared with
    the other draws as in CPython."""
    ref = random.Random(99)
    _h.rng_seed(99)
    seq = list(range(13))
    for k in range(500):
        assert _h.rng_uniform(-1.0, 1.0) == ref.uniform(-1.0, 1.0)
        assert _h.rng_gauss(0.5, 2.0) == ref.gauss(0.5, 2.0)
        if k % 3 == 0:
            assert _h.rng_randrange(7) == ref.randrange(7)
        assert seq[_h.rng_choice_index(len(seq))] == ref.choice(seq)
        assert _h.rng_uniform(3, 11) == ref.uniform(3, 11)


@pytest.mark.parametrize("seed", [-5, 2 ** 200 + 3, True, 2.5, -0.0,
                                  "abc", b"\x00\x01", bytearray(b"xyz"), ""])
def test_set_random_seed_takes_every_type_random_seed_takes(seed):
    ref = random.Random(seed)
    App.g_kSystemWrapper.SetRandomSeed(seed)
    assert [App.g_kSystemWrapper.GetRandomNumber(1000) for _ in range(50)] \
        == [ref.randrange(1000) for _ in range(50)]


def test_set_random_seed_refuses_what_random_seed_refuses():
    with pytest.raises(TypeError):
        random.Random().seed([1, 2])
    with pytest.raises(TypeError):
        App.g_kSystemWrapper.SetRandomSeed([1, 2])


def test_set_random_seed_clears_the_gauss_cache():
    ref = random.Random(4)
    _h.rng_seed(4)
    _h.rng_gauss(0.0, 1.0)              # leaves a cached second value
    ref.gauss(0.0, 1.0)
    App.g_kSystemWrapper.SetRandomSeed(4)
    ref.seed(4)
    assert _h.rng_gauss(0.0, 1.0) == ref.gauss(0.0, 1.0)


def test_unseeded_is_entropy_seeded():
    _h.rng_seed(None)
    a = [_h.rng_randrange(1 << 30) for _ in range(4)]
    _h.rng_seed(None)
    b = [_h.rng_randrange(1 << 30) for _ in range(4)]
    assert a != b


# ── GetRandomNumber's own rules ─────────────────────────────────────────────

def test_non_positive_n_is_zero_without_a_draw():
    _h.rng_seed(3)
    before = _h.rng_state()
    for n in (0, -1, -7.5, -(2 ** 70)):
        assert App.g_kSystemWrapper.GetRandomNumber(n) == 0
    assert _h.rng_state() == before


def test_float_n_truncates_as_python_int():
    ref = random.Random(8)
    App.g_kSystemWrapper.SetRandomSeed(8)
    got = [App.g_kSystemWrapper.GetRandomNumber(7.9) for _ in range(100)]
    assert got == [ref.randrange(7) for _ in range(100)]
    # 0 < n < 1: int(n) is 0, randrange(0) raises (today's answer).
    with pytest.raises(ValueError):
        App.g_kSystemWrapper.GetRandomNumber(0.5)


def test_get_random_number_answers_from_p_in_scope():
    _h.rng_seed(6)
    s1 = _h.rng_state()
    prng.reset()
    with prng.scope():
        assert _h.presrng_scope_depth() == 1
        got = [App.g_kSystemWrapper.GetRandomNumber(1000) for _ in range(5)]
        assert App.g_kSystemWrapper.GetRandomNumber(0) == 0
    assert _h.presrng_scope_depth() == 0
    assert _h.rng_state() == s1
    prng.reset()
    assert got == [prng.rand(1000) for _ in range(5)]


def test_the_scope_depth_is_per_thread_in_c():
    seen = {}

    def other():
        seen["depth"] = _h.presrng_scope_depth()

    with prng.scope():
        with prng.scope():
            t = threading.Thread(target=other)
            t.start()
            t.join(5.0)
            assert _h.presrng_scope_depth() == 2
    assert seen["depth"] == 0


def test_get_random_number_and_set_random_seed_refuse_off_the_main_thread():
    """CPA-53 (the hygiene phase, Ruling H-1): a mod's thread calling the
    SDK's GetRandomNumber or SetRandomSeed raises before it draws or seeds
    (an off-main draw would silently shift the seeded game stream); the
    main thread still draws."""
    App.g_kSystemWrapper.SetRandomSeed(5)
    before = _h.rng_state()
    out = {}

    def other():
        for name, call in (
                ("GetRandomNumber",
                 lambda: App.g_kSystemWrapper.GetRandomNumber(10)),
                ("SetRandomSeed",
                 lambda: App.g_kSystemWrapper.SetRandomSeed(9))):
            try:
                call()
                out[name] = None
            except RuntimeError as e:
                out[name] = str(e)

    t = threading.Thread(target=other)
    t.start()
    t.join(5.0)
    assert out == {
        "GetRandomNumber":
            "rng_get_random_number: off the main thread; nothing was written",
        "SetRandomSeed": "rng_seed: off the main thread; nothing was written"}
    assert _h.rng_state() == before
    App.g_kSystemWrapper.GetRandomNumber(10)
    assert _h.rng_state() != before


def test_set_random_seed_checks_the_thread_before_its_seed_conversion():
    """The hygiene phase's slice 1.3 (s1.1 review m-5): SetRandomSeed's
    conversion (App._random_seed_key) can run the seed's own Python (a str
    subclass's encode), so off the main thread the check comes first: the
    same RuntimeError for any seed, an unsupported one included, and the
    seed's code never runs there."""
    ran = []

    class Seed(str):
        def encode(self, *a, **k):
            ran.append(threading.get_ident())
            return str.encode(self, *a, **k)
    App.g_kSystemWrapper.SetRandomSeed(5)
    before = _h.rng_state()
    out = []

    def other():
        for seed in (Seed("x"), [1, 2]):
            try:
                App.g_kSystemWrapper.SetRandomSeed(seed)
                out.append(None)
            except BaseException as e:          # noqa: BLE001
                out.append((type(e).__name__, str(e)))

    t = threading.Thread(target=other)
    t.start()
    t.join(5.0)
    assert out == [("RuntimeError",
                    "rng_seed: off the main thread; nothing was written")] * 2
    assert ran == []
    assert _h.rng_state() == before
    App.g_kSystemWrapper.SetRandomSeed(Seed("x"))   # main: converted, seeded
    assert ran == [threading.get_ident()]


def test_randrange_and_choice_refuse_an_empty_range_like_python():
    with pytest.raises(ValueError):
        _h.rng_randrange(0)
    with pytest.raises(IndexError):
        _h.rng_choice_index(0)


# ── The state accessor ──────────────────────────────────────────────────────

def test_state_round_trips_including_the_gauss_cache():
    _h.rng_seed(21)
    _h.rng_gauss(0.0, 1.0)
    st = _h.rng_state()
    assert isinstance(st, bytes)
    a = [_h.rng_gauss(0.0, 1.0), _h.rng_randrange(10 ** 9),
         _h.rng_uniform(0, 1)]
    _h.rng_setstate(st)
    assert _h.rng_state() == st
    assert [_h.rng_gauss(0.0, 1.0), _h.rng_randrange(10 ** 9),
            _h.rng_uniform(0, 1)] == a


@pytest.mark.parametrize("seed", SEEDS)
def test_state_is_cpythons_state_draw_for_draw(seed):
    """The whole generator state, not only the draws, is CPython's: after
    seeding and after a mix of draws (a gauss pair cached and consumed)."""
    from tests.helpers import game_rng_ref
    ref = random.Random(seed)
    _h.rng_seed(seed)
    assert _h.rng_state() == game_rng_ref.state_of(ref)
    for k in range(700):                    # past a 624-word regeneration
        _h.rng_randrange(2 ** 33 + k)
        ref.randrange(2 ** 33 + k)
        if k % 5 == 0:
            _h.rng_gauss(0.0, 1.0)
            ref.gauss(0.0, 1.0)
        assert _h.rng_state() == game_rng_ref.state_of(ref)
    game_rng_ref.load(random.Random(seed + 1))
    assert _h.rng_randrange(10 ** 6) == random.Random(seed + 1).randrange(
        10 ** 6)


def test_setstate_refuses_a_bad_state():
    with pytest.raises(ValueError):
        _h.rng_setstate(b"short")


# ── Every moved draw site takes the C stream ────────────────────────────────

def _moves_c_not_module(fn):
    """`fn()` advances the C stream and leaves module `random` alone; the
    result is reproducible from the same C state."""
    _h.rng_seed(31)
    s2 = random.getstate()
    st = _h.rng_state()
    a = fn()
    assert _h.rng_state() != st, "the C stream did not move"
    assert random.getstate() == s2, "module random moved"
    _h.rng_setstate(st)
    assert fn() == a


def test_random_point_on_model_draws_the_c_stream():
    from engine.appc.objects import ObjectClass
    obj = ObjectClass()
    obj.SetTranslateXYZ(1.0, 2.0, 3.0)
    obj.SetRadius(10.0)

    def draw():
        p = obj.GetRandomPointOnModel()
        return (p.x, p.y, p.z)
    _moves_c_not_module(draw)


def test_random_orientation_draws_the_c_stream():
    from engine.appc.objects import ObjectClass
    obj = ObjectClass()

    def draw():
        obj.RandomOrientation()
        return obj.GetWorldRotation().as_tuple()
    _moves_c_not_module(draw)


def test_death_cascade_rolls_draw_the_c_stream():
    from engine.appc import death_cascade
    _moves_c_not_module(lambda: death_cascade.plan(10.0))


def test_debris_spin_draws_the_c_stream():
    from engine.appc import debris_chunk
    from tests.helpers.chunk_parent import chunk_parent
    from tests.helpers.viewed_set import release_viewed_set
    # A real parent (debris_chunk.spawn is C and refuses a double: T20
    # slice 20-R1, OD-R9).
    parent = chunk_parent()

    def draw():
        c = debris_chunk.spawn(_h.create_instance(0), parent, 5,
                               (0.5, 0.0, 0.0), 0.3, 100.0, 50)
        w = _h.chunk_row(c)[3]
        _h.chunks_clear(True)
        return tuple(w)
    try:
        _moves_c_not_module(draw)
    finally:
        _h.chunks_clear(True)
        release_viewed_set()


def test_random_ai_pick_draws_the_c_stream():
    from engine.appc.ai import (ArtificialIntelligence, PlainAI_Create,
                                RandomAI_Create)
    from engine.appc.ai_driver import tick_ai

    class _Leaf:
        def GetNextUpdateTime(self):
            return 0.0

        def Update(self):
            return ArtificialIntelligence.US_ACTIVE

    def draw():
        rnd = RandomAI_Create(None, "rnd")
        kids = []
        for i in range(5):
            ai = PlainAI_Create(None, "c%d" % i)
            ai_fields.set(ai, "_script_instance", _Leaf())
            rnd.AddAI(ai)
            kids.append(ai)
        tick_ai(rnd, 0.0)
        return kids.index(ai_fields.attr(rnd, "_current_child"))
    _moves_c_not_module(draw)
    # The pick is CPython's choice over the untried list.
    _h.rng_seed(31)
    assert draw() == random.Random(31).choice(range(5))
