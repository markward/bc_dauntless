"""Native P (engine/appc/presentation_rng.py forwarding to
native/src/host/presentation_rng.cc; native App layer Stage 9+10 Task D1,
spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2
D1, decision 3: P re-sequenced with a simple native generator, not an
MT19937 port).

Pins the generator against a Python reference (xoshiro256** seeded by
splitmix64), Python's randrange argument rules and errors, the gauss
formula and cache, ``state()``, the test-only script (exactly
``hit_present_corpus.ScriptedP``'s mapping, which R9 / R10 were recorded
with) and the test-only draw log (``contract_vectors.p_event``'s events, in
call order, whoever draws).
"""
import gc
import math
import random
import sys
import warnings

import pytest

import App
import _dauntless_host as _h

from engine.appc import presentation_rng as prng
from tests.helpers import contract_vectors as cv
from tests.helpers.hit_present_corpus import ScriptedP

_M = (1 << 64) - 1


class _Ref:
    """xoshiro256** seeded by splitmix64: the native generator's reference."""

    def __init__(self, seed=prng.PRESENTATION_SEED):
        x = seed & _M
        self.s = []
        for _ in range(4):
            x = (x + 0x9E3779B97F4A7C15) & _M
            z = x
            z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M
            z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M
            self.s.append(z ^ (z >> 31))
        self.gauss_next = None

    @staticmethod
    def _rotl(x, k):
        return ((x << k) | (x >> (64 - k))) & _M

    def next(self):
        s = self.s
        result = (self._rotl((s[1] * 5) & _M, 7) * 9) & _M
        t = (s[1] << 17) & _M
        s[2] ^= s[0]
        s[3] ^= s[1]
        s[1] ^= s[2]
        s[0] ^= s[3]
        s[2] ^= t
        s[3] = self._rotl(s[3], 45)
        return result

    def below(self, n):
        threshold = (1 << 64) % n
        while True:
            r = self.next()
            if r >= threshold:
                return r % n

    def random(self):
        return (self.next() >> 11) * (1.0 / 9007199254740992.0)

    def gauss(self, mu, sigma):
        z, self.gauss_next = self.gauss_next, None
        if z is None:
            x2pi = self.random() * (2.0 * math.pi)
            g2rad = math.sqrt(-2.0 * math.log(1.0 - self.random()))
            z = math.cos(x2pi) * g2rad
            self.gauss_next = math.sin(x2pi) * g2rad
        return mu + z * sigma


@pytest.fixture(autouse=True)
def _fresh():
    prng.reset()
    yield
    _h.presrng_set_log(None)
    _h.presrng_script(None)
    prng.reset()


# ── The generator ───────────────────────────────────────────────────────────

def test_the_python_generator_is_gone():
    assert not hasattr(prng, "_rng")
    assert prng.rand is _h.presrng_rand
    assert prng.random is _h.presrng_random


def test_the_native_default_seed_is_presentation_seed():
    _h.presrng_reset()
    native_default = _h.presrng_state()
    prng.reset()
    assert _h.presrng_state() == native_default
    prng.reset(prng.PRESENTATION_SEED + 1)
    assert _h.presrng_state() != native_default


def test_the_stream_is_xoshiro256starstar_seeded_by_splitmix64():
    ref = _Ref()
    got = [prng.random() for _ in range(5)] + [prng.rand(1000) for _ in range(20)]
    want = [ref.random() for _ in range(5)] + [ref.below(1000) for _ in range(20)]
    assert got == want
    prng.reset(1234)
    ref = _Ref(1234)
    assert [prng.rand(1 << 40) for _ in range(5)] == \
        [ref.below(1 << 40) for _ in range(5)]
    prng.reset(-1)                          # any int: reduced mod 2^64
    ref = _Ref(-1)
    assert prng.random() == ref.random()


def test_uniform_and_gauss_take_pythons_formulas():
    ref = _Ref()
    a = prng.uniform(2.0, 3.0)
    r = ref.random()
    assert a == 2.0 + (3.0 - 2.0) * r
    assert [prng.gauss(1.0, 2.0) for _ in range(5)] == \
        [ref.gauss(1.0, 2.0) for _ in range(5)]
    prng.gauss(0.0, 1.0)                    # leaves the second value cached
    prng.reset()                            # ...which reset clears
    ref = _Ref()
    assert prng.gauss(0.0, 1.0) == ref.gauss(0.0, 1.0)


def test_rand_has_get_random_number_semantics():
    assert prng.rand(0) == 0
    assert prng.rand(-3) == 0
    s = _h.presrng_state()
    prng.rand(0)
    assert _h.presrng_state() == s                # no draw for n <= 0
    for _ in range(50):
        n = prng.rand(10)
        assert type(n) is int and 0 <= n < 10
    assert prng.rand(7.9) in range(7)       # int(n), as GetRandomNumber
    with pytest.raises(ValueError, match="empty range for randrange"):
        prng.rand(0.5)                      # as randrange(int(0.5)) did


_RANGE_CASES = [
    (5,), (1,), (0,), (-2,), (5, 50), (5, 5), (5, 3), (0, 10, 3), (10, 0, -3),
    (0, 10, 0), (0, 10, -1), (10, 0, 2), (5, None), (5, None, 2), (5, None, 1),
    (5.0,), (5.5,), (2, 9.0), (2, 9.5), (2, 9, 2.0), (2, 9, 2.5), ("x",),
    ("5",), (None,), (True, 3), (-10, -2, 3), (2 ** 40, 2 ** 41, 7),
]


def _outcome(fn, args):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            v = fn(*args)
        except Exception as e:      # noqa: BLE001 - the parity is the point
            return ("raise", type(e), str(e), [x.category for x in w])
    return ("ok", type(v), [x.category for x in w])


@pytest.mark.parametrize("args", _RANGE_CASES, ids=repr)
def test_randrange_follows_pythons_argument_rules_and_errors(args):
    want = _outcome(random.Random(3).randrange, args)
    assert _outcome(prng.randrange, args) == want
    if want[0] == "ok":
        legal = (range(int(args[0])) if len(args) == 1 or args[1] is None
                 else range(*[int(a) for a in args]))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            for _ in range(50):
                assert prng.randrange(*args) in legal


def test_randrange_takes_one_to_three_arguments():
    with pytest.raises(TypeError):
        prng.randrange()
    with pytest.raises(TypeError):
        prng.randrange(1, 2, 3, 4)


def test_state_moves_with_a_draw_and_never_with_a_gameplay_draw():
    fresh = _h.presrng_state()
    assert isinstance(fresh, tuple) and all(type(x) is int for x in fresh)
    App.g_kSystemWrapper.GetRandomNumber(1000)          # S1, outside a scope
    random.random()                                     # S2
    assert _h.presrng_state() == fresh
    prng.rand(1000)
    assert _h.presrng_state() != fresh
    prng.reset()
    assert _h.presrng_state() == fresh
    with prng.scope():
        App.g_kSystemWrapper.GetRandomNumber(1000)      # P, inside a scope
    assert _h.presrng_state() != fresh


def test_draw_off_main_raises():
    """Native App layer Stage 11+12 Task A2 (spec ruling 7): P is main
    thread only. Each draw binding called on a thread other than
    the main thread raises before it draws or logs; P does not
    move."""
    import threading
    seen = []
    _h.presrng_set_log(lambda method, args: seen.append(method))
    fresh = _h.presrng_state()
    out = {}

    def other():
        for name, args in (("rand", (10,)), ("random", ()),
                           ("uniform", (0.0, 1.0)), ("gauss", (0.0, 1.0)),
                           ("randrange", (5,))):
            try:
                getattr(prng, name)(*args)
                out[name] = None
            except RuntimeError as e:
                out[name] = str(e)

    t = threading.Thread(target=other)
    t.start()
    t.join(5.0)
    assert out == {name: "presentation_rng: off the main thread; nothing was written"
                   for name in ("rand", "random", "uniform", "gauss",
                                "randrange")}
    assert seen == []
    assert _h.presrng_state() == fresh
    prng.rand(10)                           # the main thread still draws
    assert seen == ["rand"]


def test_reset_off_main_raises():
    """CPA-53 (the hygiene phase's slice 1.1): P's reseed is a write of the
    state the main-thread draws read, so off the main thread it raises
    before the seed's conversion; P does not move. The presentation scope
    is per thread (test_the_scope_depth_is_per_thread_in_c): its enter and
    exit stay callable on any thread."""
    import threading
    prng.rand(10)                           # P away from any seed's state
    moved = _h.presrng_state()
    out = {}

    def other():
        for args in ((), (5,), ("not an int",)):
            try:
                prng.reset(*args)
                out[args] = None
            except Exception as e:          # noqa: BLE001 (which one)
                out[args] = "%s: %s" % (type(e).__name__, e)

    t = threading.Thread(target=other)
    t.start()
    t.join(5.0)
    assert out == {args: "RuntimeError: presrng_reset: off the main thread; "
                         "nothing was written"
                   for args in ((), (5,), ("not an int",))}
    assert _h.presrng_state() == moved
    prng.reset()                            # the main thread still reseeds
    assert _h.presrng_state() != moved


# ── The test-only script ────────────────────────────────────────────────────

def _calls():
    """A mixed draw sequence (every method, every argument shape)."""
    return [("rand", (10,)), ("random", ()), ("uniform", (2.0, 4.0)),
            ("gauss", (1.0, 2.0)), ("randrange", (7,)),
            ("randrange", (5, 50)), ("randrange", (10, 0, -3)),
            ("rand", (0,)), ("rand", (3.7,)), ("uniform", (-1, 1)),
            ("randrange", (0, 100, 7)), ("gauss", (0, 1))] * 3


def _scripted_p(sp):
    """The module functions as they ran over ScriptedP (rand's n <= 0 and
    int(n) rules are presentation_rng's, the rest ScriptedP's)."""
    def rand(n):
        return 0 if n <= 0 else sp.randrange(int(n))
    return {"rand": rand, "random": sp.random, "uniform": sp.uniform,
            "gauss": sp.gauss, "randrange": sp.randrange}


def test_the_script_maps_each_value_exactly_as_scripted_p():
    sp = ScriptedP()
    _h.presrng_script(sp.values)
    want_fns = _scripted_p(sp)
    for name, args in _calls():
        got = getattr(prng, name)(*args)
        want = want_fns[name](*args)
        assert (type(got), got) == (type(want), want), (name, args)


def test_reset_restarts_the_script_and_none_ends_it():
    _h.presrng_script((7, 2, 9))
    assert [prng.rand(100) for _ in range(4)] == [7, 2, 9, 7]
    prng.reset()                                        # ScriptedP.seed
    assert prng.rand(100) == 7
    _h.presrng_script(None)
    prng.reset()
    assert prng.rand(1000) == _Ref().below(1000)
    with pytest.raises(ValueError):
        _h.presrng_script(())


# ── The test-only draw log ──────────────────────────────────────────────────

def test_the_draw_log_reports_every_call_in_order_with_its_arguments():
    seen = []
    _h.presrng_set_log(lambda method, args: seen.append((method, args)))
    prng.rand(0)
    prng.rand(4.5)
    prng.random()
    prng.uniform(0, 1.5)
    prng.gauss(0.0, 1)
    prng.randrange(3, 9)
    with pytest.raises(ValueError):
        prng.randrange(0)                   # logged before its error...
    with pytest.raises(ValueError):
        prng.randrange("x")                 # ...and before its conversion
    with prng.scope():
        App.g_kSystemWrapper.GetRandomNumber(6)
    assert seen == [("rand", (0,)), ("rand", (4.5,)), ("random", ()),
                    ("uniform", (0, 1.5)), ("gauss", (0.0, 1)),
                    ("randrange", (3, 9)), ("randrange", (0,)),
                    ("randrange", ("x",)), ("rand", (6,))]
    assert [type(a) for _, args in seen for a in args] == \
        [int, float, int, float, float, int, int, int, int, str, int]


def test_install_p_log_records_p_events_through_the_native_log():
    """contract_vectors.install_p_log, retargeted: the sink gets
    p_event rows (floats by hex), the script is ScriptedP's, and the
    MonkeyPatch's undo switches both off."""
    mp = pytest.MonkeyPatch()
    sink = []
    try:
        cv.install_p_log(mp, sink, ScriptedP())
        a = prng.rand(10)
        sink.append("between")
        b = prng.uniform(0.25, 1.0)
    finally:
        mp.undo()
    assert sink == [cv.p_event("rand", (10,)), "between",
                    cv.p_event("uniform", (0.25, 1.0))]
    assert (a, b) == (7, 0.25 + (1.0 - 0.25) * 0.002)
    assert _h.presrng_test_hooks() == (None, None)
    prng.reset()
    assert prng.rand(1000) == _Ref().below(1000)        # the real generator


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_the_hooks_read_is_the_state_before_any_python_runs():
    """CPA-66 (hygiene 5.1, s1.1 m-3): presrng_test_hooks copies the script
    before it allocates; a collection's callback that sets another script
    meanwhile does not reach the answer, which is the script as the read
    began, its log too. (Thirty values: a tuple past the free list's 20 is
    a fresh allocation, so it may collect.)"""
    was, now = tuple(range(30)), tuple(range(100, 130))
    log_was, log_now = (lambda *a: None), (lambda *a: None)
    _h.presrng_script(was)
    _h.presrng_set_log(log_was)
    ran = []

    def write_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.presrng_script(now)
            _h.presrng_set_log(log_now)

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.callbacks.append(write_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.presrng_test_hooks()
    finally:
        gc.disable()
        if write_meanwhile in gc.callbacks:
            gc.callbacks.remove(write_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold
    try:
        assert ran == ["start"]
        assert got == (log_was, was)
        assert _h.presrng_test_hooks() == (log_now, now)
    finally:
        _h.presrng_script(None)
        _h.presrng_set_log(None)
