"""The TimeSlice differential (native App layer Stage 8, Task 8b.1).

`tests/helpers/time_slice_oracle.py` is the frozen Python TimeSlice process
manager (engine/appc/time_slice.py:24-27, 30-220, 223-224, verbatim);
`tests/helpers/time_slice_diff.py` drives seeded, re-entrant op sequences and
the named cases below against any implementation in ``time_slice_diff.IMPLS``
and returns a comparable trace. Here the oracle is compared with ``live``
(whatever engine/appc/time_slice.py runs today); later 8b tasks make ``live``
the C table, and this file stays the authority (spec section 4).

Seed count: ``DAUNTLESS_TIME_SLICE_SEEDS`` (default 1500), first seed
``DAUNTLESS_TIME_SLICE_SEED0`` (default 0), ops per seed
``DAUNTLESS_TIME_SLICE_OPS`` (default 200); the gc mode (automatic gc on,
time_slice_diff's module docstring) runs ``DAUNTLESS_TIME_SLICE_GC_SEEDS``
(default 300) seeds from the same first seed.
"""
from __future__ import annotations

import ast
import gc
import os
from pathlib import Path

import pytest

from tests.helpers import time_slice_diff as diff
from tests.helpers import time_slice_oracle as oracle

_SEEDS = int(os.environ.get("DAUNTLESS_TIME_SLICE_SEEDS", "1500"))
_SEED0 = int(os.environ.get("DAUNTLESS_TIME_SLICE_SEED0", "0"))
_OPS = int(os.environ.get("DAUNTLESS_TIME_SLICE_OPS", "200"))
_GC_SEEDS = int(os.environ.get("DAUNTLESS_TIME_SLICE_GC_SEEDS", "300"))

_ROOT = Path(__file__).resolve().parents[2]


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


# -- the oracle is the Python manager, verbatim ---------------------------

def test_oracle_bodies_match_the_python_still_in_time_slice():
    """Every oracle class and constant whose live counterpart is still
    Python is the same AST (docstrings included). A port lists what it
    replaced in ``oracle.PORTED`` and leaves the oracle text alone."""
    checked, mismatched = diff.compare_with_live()
    assert not mismatched, mismatched
    assert checked == len(oracle.FROZEN) - len(oracle.PORTED)


def test_oracle_imports_no_engine_code():
    """The oracle runs with nothing it replaces: its only import is
    weakref (spec section 4, "importing nothing it replaces")."""
    src = (_ROOT / "tests/helpers/time_slice_oracle.py").read_text()
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported == {"weakref"}, imported


def test_the_two_impls_are_different_classes():
    """The differential compares two implementations, never one with
    itself."""
    live, orc = diff.IMPLS["live"](), diff.IMPLS["oracle"]()
    assert live.TimeSliceProcessManager is not orc.TimeSliceProcessManager
    assert live.TimeSliceProcess is not orc.TimeSliceProcess
    assert live.g_kAIManager is not orc.g_kAIManager


# -- named cases ----------------------------------------------------------

@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_named_case_matches_the_oracle(name):
    a = diff.run_case(name, "live")
    b = diff.run_case(name, "oracle")
    _assert_same(a, b, name)
    # Each case shows what it is named for (so a case can't go quiet).
    missing = diff.missing_in_order(b, diff.CASES[name]["must"])
    assert missing is None, "%s: missing (in order) %r" % (name, missing)
    for row in diff.CASES[name].get("must_not", ()):
        assert row not in b, "%s: unexpected %r" % (name, row)
    # Lifetime: once the run lets go and collects, nothing is left alive.
    assert b[-1] == diff.EMPTY_END, b[-1]


# -- the seeded fuzz ------------------------------------------------------

def test_seeded_fuzz_matches_the_oracle():
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        a = diff.run(seed, "live", n_ops=_OPS)
        b = diff.run(seed, "oracle", n_ops=_OPS)
        _assert_same(a, b, "seed %d" % seed)
        assert b[-1] == diff.EMPTY_END, (seed, b[-1])


def test_seeded_fuzz_covers_every_op_and_rule():
    """Over the default seeds the fuzz reaches every op, every in-Update
    action and each rule's interesting case at least a few times."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + min(_SEEDS, 300)):
        diff.run(seed, "oracle", n_ops=_OPS, stats=stats)
    missing = [k for k in diff.COVERAGE_KEYS if stats.counts.get(k, 0) < 3]
    assert not missing, (missing, dict(stats.counts))


# -- the gc mode: automatic collections at points no script chose ---------

def test_gc_mode_fuzz_matches_the_oracle():
    """Automatic gc on at a low threshold: a cyclic process or owner the
    run dropped dies wherever a collection lands (mid-Update, mid-tick,
    inside today's _live()), and the trace and the lifetime rows still
    agree with the oracle's."""
    for seed in range(_SEED0, _SEED0 + _GC_SEEDS):
        a = diff.run(seed, "live", n_ops=_OPS, gc_mode=True)
        b = diff.run(seed, "oracle", n_ops=_OPS, gc_mode=True)
        _assert_same(a, b, "gc seed %d" % seed)
        assert b[-1] == diff.EMPTY_END, (seed, b[-1])


def test_gc_mode_trace_does_not_depend_on_when_collections_run():
    """The control that makes the gc mode fit for a port whose table
    allocates differently (spec 3.2 "Platform"): the same seed's gc-mode
    trace is identical with automatic gc off and at three thresholds, so
    only the implementation, never the collector's timing, can move it."""
    for seed in range(_SEED0, _SEED0 + min(_GC_SEEDS, 60)):
        ref = diff.run(seed, "oracle", n_ops=_OPS, gc_mode=True,
                       gc_threshold=None)
        for threshold in (diff.GC_THRESHOLD, (1, 1, 1), (50, 3, 3)):
            got = diff.run(seed, "oracle", n_ops=_OPS, gc_mode=True,
                           gc_threshold=threshold)
            _assert_same(ref, got, "seed %d at %r" % (seed, threshold))


def test_gc_mode_covers_automatic_deaths():
    """Over the gc seeds, automatic collections free forgotten processes
    inside ticks, and processes and owners are forgotten, a few times."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + min(_GC_SEEDS, 150)):
        diff.run(seed, "oracle", n_ops=_OPS, stats=stats, gc_mode=True)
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
