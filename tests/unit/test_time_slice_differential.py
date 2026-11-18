"""The TimeSlice differential (native App layer Stage 8, Tasks 8b.1 and 8.end).

`tests/helpers/time_slice_diff.py` drives seeded, re-entrant op sequences and
the named cases below through the live TimeSlice (engine/appc/time_slice.py,
the C record and table since Task 8b.3) and returns a comparable trace. The
frozen Python oracle it was compared with retired at Stage 8.end: its traces
are the recorded vectors, which tests/unit/test_time_slice_vectors.py
replays (spec section 4). What stays here is what does not need the oracle:
each named case shows what it is named for, every run lets go of
everything, the fuzz reaches every op and rule, and the gc mode's trace does
not depend on when collections run.

Seed count: ``DAUNTLESS_TIME_SLICE_SEEDS`` (default 1500), first seed
``DAUNTLESS_TIME_SLICE_SEED0`` (default 0), ops per seed
``DAUNTLESS_TIME_SLICE_OPS`` (default 200); the gc mode (automatic gc on,
time_slice_diff's module docstring) runs ``DAUNTLESS_TIME_SLICE_GC_SEEDS``
(default 300) seeds from the same first seed.
"""
from __future__ import annotations

import gc
import os

import pytest

from tests.helpers import time_slice_diff as diff

_SEEDS = int(os.environ.get("DAUNTLESS_TIME_SLICE_SEEDS", "1500"))
_SEED0 = int(os.environ.get("DAUNTLESS_TIME_SLICE_SEED0", "0"))
_OPS = int(os.environ.get("DAUNTLESS_TIME_SLICE_OPS", "200"))
_GC_SEEDS = int(os.environ.get("DAUNTLESS_TIME_SLICE_GC_SEEDS", "300"))


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


# -- named cases ----------------------------------------------------------

@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_named_case_shows_what_it_is_named_for(name):
    b = diff.run_case(name, "live")
    # Each case shows what it is named for (so a case can't go quiet).
    missing = diff.missing_in_order(b, diff.CASES[name]["must"])
    assert missing is None, "%s: missing (in order) %r" % (name, missing)
    for row in diff.CASES[name].get("must_not", ()):
        assert row not in b, "%s: unexpected %r" % (name, row)
    # Lifetime: once the run lets go and collects, nothing is left alive.
    assert b[-1] == diff.EMPTY_END, b[-1]


# -- the seeded fuzz ------------------------------------------------------

def test_seeded_fuzz_lets_go_of_everything():
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        b = diff.run(seed, "live", n_ops=_OPS)
        assert b[-1] == diff.EMPTY_END, (seed, b[-1])


def test_seeded_fuzz_covers_every_op_and_rule():
    """Over the default seeds the fuzz reaches every op, every in-Update
    action and each rule's interesting case at least a few times."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + min(_SEEDS, 300)):
        diff.run(seed, "live", n_ops=_OPS, stats=stats)
    missing = [k for k in diff.COVERAGE_KEYS if stats.counts.get(k, 0) < 3]
    assert not missing, (missing, dict(stats.counts))


# -- the gc mode: automatic collections at points no script chose ---------

def test_gc_mode_fuzz_lets_go_of_everything():
    """Automatic gc on at a low threshold: a cyclic process or owner the
    run dropped dies wherever a collection lands (mid-Update, mid-tick,
    inside _live()), and every run still ends with nothing alive."""
    for seed in range(_SEED0, _SEED0 + _GC_SEEDS):
        b = diff.run(seed, "live", n_ops=_OPS, gc_mode=True)
        assert b[-1] == diff.EMPTY_END, (seed, b[-1])


def test_gc_mode_trace_does_not_depend_on_when_collections_run():
    """The control that makes the gc mode fit for a port whose table
    allocates differently (spec 3.2 "Platform"): the same seed's gc-mode
    trace is identical with automatic gc off and at three thresholds, so
    only the implementation, never the collector's timing, can move it."""
    for seed in range(_SEED0, _SEED0 + min(_GC_SEEDS, 60)):
        ref = diff.run(seed, "live", n_ops=_OPS, gc_mode=True,
                       gc_threshold=None)
        for threshold in (diff.GC_THRESHOLD, (1, 1, 1), (50, 3, 3)):
            got = diff.run(seed, "live", n_ops=_OPS, gc_mode=True,
                           gc_threshold=threshold)
            _assert_same(ref, got, "seed %d at %r" % (seed, threshold))


def test_gc_mode_covers_automatic_deaths():
    """Over the gc seeds, automatic collections free forgotten processes
    inside ticks, and processes and owners are forgotten, a few times."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + min(_GC_SEEDS, 150)):
        diff.run(seed, "live", n_ops=_OPS, stats=stats, gc_mode=True)
    missing = [k for k in diff.GC_COVERAGE_KEYS if stats.counts.get(k, 0) < 3]
    assert not missing, (missing, {k: v for k, v in stats.counts.items()
                                   if k.startswith("gc:")})


def test_gc_mode_leaves_gc_as_it_was():
    was = (gc.isenabled(), gc.get_threshold(), list(gc.callbacks))
    diff.run(3, "live", n_ops=_OPS, gc_mode=True)
    assert (gc.isenabled(), gc.get_threshold(), list(gc.callbacks)) == was


def test_a_run_leaves_nothing_behind():
    live = diff.IMPLS["live"]()
    was_enabled = gc.isenabled()
    diff.run(7, "live", n_ops=_OPS)
    assert gc.isenabled() == was_enabled
    assert live.g_kAIManager._live() == []
    gc.collect()
    assert diff.alive_fuzz_objects() == 0
