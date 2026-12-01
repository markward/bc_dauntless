"""The shuttle service's own random stream is C (C runtime phase 2 T19b S7a,
Ruling T19b-1; native/src/host/shuttle_native.h): a private game_rng Stream.
`_h.shuttle_set_rng(r)` COPIES `r.getstate()` into it, and the dock pick
(`random.Random.choice`) is `list[_h.shuttle_rng_choice_index(len(list))]`,
so a seeded run draws exactly as the deleted module-global Random did."""
from tests.helpers import main_thread
import copy
import random
import threading

import pytest

import _dauntless_host as _h
from engine.appc import native_combat as nc
from engine.systems import shuttle_service as ss

_SEEDS = (0, 7, 1701, 2 ** 40 + 3)


def _primed(seed, pre):
    r = random.Random(seed)
    for _ in range(pre):
        r.random()
    return r


@pytest.mark.parametrize("pre", (0, 3, 400), ids=lambda k: "pre%d" % k)
@pytest.mark.parametrize("seed", _SEEDS)
def test_the_choice_index_is_randoms_draw_for_draw(seed, pre):
    """200 draws for n in 1..4 equal a copy's `_randbelow(n)` (choice's
    index). 400 pre-draws (800 words) load a mid-buffer index."""
    r = _primed(seed, pre)
    _h.shuttle_set_rng(r)
    ref = copy.deepcopy(r)
    got = [_h.shuttle_rng_choice_index(n) for _ in range(50) for n in (1, 2, 3, 4)]
    want = [ref._randbelow(n) for _ in range(50) for n in (1, 2, 3, 4)]
    assert got == want


@pytest.mark.parametrize("seed", _SEEDS)
def test_a_one_element_choice_still_draws(seed):
    """CPython's _randbelow(1) draws getrandbits(1) (and redraws a 1), so a
    one-element choice moves the stream: the draws after it match a
    reference that made the same one-element draws."""
    r = random.Random(seed)
    _h.shuttle_set_rng(r)
    ref = copy.deepcopy(r)
    assert [_h.shuttle_rng_choice_index(1) for _ in range(5)] == [0] * 5
    for _ in range(5):
        ref._randbelow(1)
    got = [_h.shuttle_rng_choice_index(4) for _ in range(20)]
    assert got == [ref._randbelow(4) for _ in range(20)]
    fresh = random.Random(seed)       # the same seed, no one-element draws
    assert got != [fresh._randbelow(4) for _ in range(20)]


def test_the_stream_is_a_copy():
    """C draws never move the Random handed in."""
    r = random.Random(1701)
    before = r.getstate()
    _h.shuttle_set_rng(r)
    for _ in range(25):
        _h.shuttle_rng_choice_index(3)
    assert r.getstate() == before


def test_the_gauss_cache_loads():
    """A Random that has drawn one gauss carries gauss_next in getstate:
    the state loads and the draws still match."""
    r = random.Random(42)
    r.gauss(0.0, 1.0)
    assert r.getstate()[2] is not None
    _h.shuttle_set_rng(r)
    ref = copy.deepcopy(r)
    assert [_h.shuttle_rng_choice_index(3) for _ in range(30)] == \
        [ref._randbelow(3) for _ in range(30)]


def test_reset_leaves_the_stream_alone():
    """reset() (a mission change) never reseeds: the stream carries on."""
    r = random.Random(5)
    _h.shuttle_set_rng(r)
    ref = copy.deepcopy(r)
    got = [_h.shuttle_rng_choice_index(3) for _ in range(4)]
    ss.reset()
    got += [_h.shuttle_rng_choice_index(3) for _ in range(4)]
    assert got == [ref._randbelow(3) for _ in range(8)]


class _State:
    def __init__(self, state):
        self._state = state

    def getstate(self):
        return self._state


@pytest.mark.parametrize("bad, exc", [
    ((2, tuple(range(625)), None), ValueError),
    ((3, tuple(range(624)), None), ValueError),
    ((3, tuple([0] * 624) + (625,), None), ValueError),
    ((3, [0] * 625, None), TypeError),
    ("state", TypeError),
], ids=["version", "size", "index", "not-a-tuple", "not-a-state"])
def test_a_bad_state_raises_and_keeps_the_stream(bad, exc):
    r = random.Random(9)
    _h.shuttle_set_rng(r)
    ref = copy.deepcopy(r)
    with pytest.raises(exc):
        _h.shuttle_set_rng(_State(bad))
    assert [_h.shuttle_rng_choice_index(4) for _ in range(10)] == \
        [ref._randbelow(4) for _ in range(10)]


def test_an_empty_choice_raises():
    with pytest.raises(IndexError):
        _h.shuttle_rng_choice_index(0)


def test_off_main_set_rng_refuses_and_keeps_the_stream(monkeypatch):
    """D7-4: the thread FIRST. Off the main thread shuttle_set_rng
    raises before it reads the new Random, and the stream is as it was."""
    r = random.Random(11)
    _h.shuttle_set_rng(r)
    ref = copy.deepcopy(r)
    other = random.Random(12)
    main_thread.name_main(monkeypatch, threading.get_ident() + 1)
    with pytest.raises(RuntimeError, match="main thread"):
        _h.shuttle_set_rng(other)
    monkeypatch.undo()
    assert [_h.shuttle_rng_choice_index(4) for _ in range(10)] == \
        [ref._randbelow(4) for _ in range(10)]


@pytest.mark.parametrize("n", (4, "four"), ids=("n", "not-a-number"))
def test_off_main_choice_index_refuses_and_draws_nothing(monkeypatch, n):
    """The thread before the argument: a length that is no number is still
    the refusal, not its TypeError."""
    r = random.Random(13)
    _h.shuttle_set_rng(r)
    ref = copy.deepcopy(r)
    main_thread.name_main(monkeypatch, threading.get_ident() + 1)
    with pytest.raises(RuntimeError, match="main thread"):
        _h.shuttle_rng_choice_index(n)
    monkeypatch.undo()
    assert [_h.shuttle_rng_choice_index(4) for _ in range(10)] == \
        [ref._randbelow(4) for _ in range(10)]
