"""The timer differential (native App layer Stage 8, Tasks 8a.1 and 8.end).

`tests/helpers/timer_diff.py` drives seeded re-entrant op sequences through
the live timers (engine/appc/timers.py's C records and table, Task 8a.3) and
returns a comparable trace. The frozen Python oracle it was compared with
retired at Stage 8.end (spec docs/superpowers/specs/2026-11-18-native-app-
stage8-timers-timeslice-proximity-design.md §2.2, §4): its traces are the
recorded vectors (tests/fixtures/timer_vectors.json.gz), which the live
engine replays here, so this file stays the authority.

The fuzz's own checks stay: a run restores what it touched, a seed is
deterministic, and the fuzz reaches the situations it is meant to (on the
live side, whose traces equal the oracle's: the vectors pin that). Seeds:
first ``DAUNTLESS_TIMER_SEED0`` (default 0).
"""
from __future__ import annotations

from tests.helpers import obj_ids  # noqa: E402
import gc
import gzip
import os
import sys

import pytest

from tests.helpers import timer_diff as diff


_SEED0 = int(os.environ.get("DAUNTLESS_TIMER_SEED0", "0"))


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


@pytest.mark.parametrize("mode", diff.MODES)
def test_a_run_restores_the_managers_gc_and_registry(mode):
    import App
    from engine.core import ids
    game, real = App.g_kTimerManager, App.g_kRealtimeTimerManager
    was, threshold, err = gc.isenabled(), gc.get_threshold(), sys.stderr
    strong = obj_ids.strong_count()
    diff.run(_SEED0, "live", n_ops=80, mode=mode)
    assert App.g_kTimerManager is game
    assert App.g_kRealtimeTimerManager is real
    assert gc.isenabled() == was
    assert gc.get_threshold() == threshold
    assert gc.get_freeze_count() == 0
    assert sys.stderr is err
    assert diff._HANDLER_MODULE not in sys.modules
    assert obj_ids.strong_count() == strong     # the run's managers released


# -- the fuzz -------------------------------------------------------------

@pytest.mark.parametrize("mode", diff.MODES)
def test_fuzz_is_deterministic_per_impl(mode):
    """Two runs of one seed agree: a difference from a recorded vector is
    never harness noise."""
    for seed in range(_SEED0, _SEED0 + 15):
        _assert_same(diff.run(seed, "live", mode=mode),
                     diff.run(seed, "live", mode=mode),
                     "%s, seed %d" % (mode, seed))


#: Seeds the reach is measured over (fixed: the minimums below keep their
#: meaning whatever DAUNTLESS_TIMER_SEEDS is).
_REACH_SEEDS = range(0, 100)

#: Situations the fuzz must reach, at least this often over _REACH_SEEDS.
#: Measured 2026-11-18 (Task 8a.1, review fixes), each floor about a third
#: of the count or less.
_REACH_FLOORS = {
    "fired_after_leaving_the_table": 12,   # T4: deleted mid-walk, fires
    "gc_delete_mid_walk": 30,              # T4/T11 via SDK __del__
    "re_arm_mid_walk": 50,                 # T2/T4: Remove, Start, Add
    "re_add_mid_walk": 40,                 # T3: Remove + Add re-orders
    "act_on_a_later_timer": 100,           # T5: due-ness read at the turn
    "add_of_a_done_timer": 250,            # T8: done is sticky
    "several_periods_one_tick": 900,       # T6: collapse
    "timer_in_both_managers": 3000,        # the same timer in both
    "reset_kept_some": 30,                 # _reset_timers(keep)
    "act:raise": 25, "act:raise_base": 8,  # T9
    "act:repatch": 20,                     # T10
    "act:probe": 45,                       # T11
    "act:time_write": 8, "op:time_write": 50,   # T12
    "op:jump": 230,                        # T6 / T7
    "cyclic_timer_died": 200,              # M2: a timer in a cycle freed
    "event_died": 450,                     # M2: an event freed
}

#: Over _REACH_SEEDS under gc_auto (measured as above).
_GC_AUTO_FLOORS = {
    "armed_delete_mid_walk": 80,           # M1: __del__ inside the walk
    "fired_after_leaving_the_table": 80,   # ... and the timer still fires
    "cyclic_timer_died": 250,
}


def test_fuzz_reach():
    reach = {}
    for seed in _REACH_SEEDS:
        diff.run(seed, "live", reach=reach)
    short = {k: (reach.get(k, 0), floor) for k, floor in _REACH_FLOORS.items()
             if reach.get(k, 0) < floor}
    assert not short, short
    for name in diff.OPS:
        assert reach.get("op:" + name, 0) > 0, name
    for name in diff.ACTIONS:
        assert reach.get("act:" + name, 0) > 0, name


def test_fuzz_reach_gc_auto():
    reach = {}
    for seed in _REACH_SEEDS:
        diff.run(seed, "live", reach=reach, mode="gc_auto")
    short = {k: (reach.get(k, 0), floor)
             for k, floor in _GC_AUTO_FLOORS.items()
             if reach.get(k, 0) < floor}
    assert not short, short


# -- recorded vectors (spec §4) ---------------------------------------------
#
# tests/fixtures/timer_vectors.json.gz is the retired ORACLE's trace over
# seeds chosen by coverage, in every mode (Task 8a.4): the native timers'
# pin since the oracle retired (8.end). Gzipped deterministically (mtime 0,
# no file name: controller ruling, 8a.4 review). It cannot be re-recorded
# (the oracle is gone); never hand-edit it. The gc_auto vectors depend on
# when CPython's collector runs at threshold (1, 1, 1): a Python change that
# moves them is a finding to rule on, not a re-record (spec §4).

_VECTORS = (os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "fixtures", "timer_vectors.json.gz"))

#: Each situation key (_REACH_FLOORS; _GC_AUTO_FLOORS under gc_auto) is
#: reached at least this often by each mode's recorded vectors (measured
#: 2026-11-18: the least was 2).
_VECTOR_SITUATION_FLOOR = 2


def _vectors_bytes():
    with open(_VECTORS, "rb") as f:
        return f.read()


def test_the_vector_file_is_a_deterministic_gzip():
    raw = _vectors_bytes()
    assert raw[:3] == b"\x1f\x8b\x08"           # gzip, deflate
    assert raw[3] & 0x08 == 0                     # no file name stored
    assert raw[4:8] == b"\x00\x00\x00\x00"       # mtime 0


def test_the_vector_file_is_clean_and_covers_every_mode():
    text = gzip.decompress(_vectors_bytes()).decode("utf-8")
    assert "/Users/" not in text and "0x" not in text   # no path, no address
    doc = diff.load_vectors(_VECTORS)
    assert doc["format"] == diff.VECTORS_FORMAT
    assert doc["n_ops"] == diff.VECTOR_N_OPS
    assert {v["mode"] for v in doc["vectors"]} == set(diff.MODES)
    by_mode = {m: {} for m in diff.MODES}
    for v in doc["vectors"]:
        diff.run(v["seed"], "live", doc["n_ops"], reach=by_mode[v["mode"]],
                 mode=v["mode"])
    for mode, reach in by_mode.items():
        for name in diff.OPS:
            assert reach.get("op:" + name, 0) > 0, (mode, name)
        for name in diff.ACTIONS:
            assert reach.get("act:" + name, 0) > 0, (mode, name)
        floors = dict(_REACH_FLOORS)
        if mode == "gc_auto":
            floors.update(_GC_AUTO_FLOORS)
        short = {k: reach.get(k, 0) for k in floors
                 if reach.get(k, 0) < _VECTOR_SITUATION_FLOOR}
        assert not short, (mode, short)
        # Every situation the selection was asked to cover: whatever the
        # first VECTOR_SEED_LIMIT seeds reach in this mode.
        want = set()
        for seed in range(diff.VECTOR_SEED_LIMIT):
            r = {}
            diff.run(seed, "live", doc["n_ops"], reach=r, mode=mode)
            want |= set(r)
        assert want <= set(reach), (mode, sorted(want - set(reach)))


def test_the_live_engine_replays_every_vector():
    doc = diff.load_vectors(_VECTORS)
    for v in doc["vectors"]:
        expected, actual = diff.replay_vector(v, doc["n_ops"])
        where = diff.first_difference(expected, actual)
        assert where is None, "%s seed %d: %s" % (v["mode"], v["seed"], where)


# -- the order a walk's timers are released in (8a.3 review M1) -------------
#
# timer_diff sorts the ``del`` rows of one batch (a collection's finaliser
# order is the collector's), so the fuzz cannot see the ORDER in which a
# walk releases its snapshot. It is SDK-visible all the same (an event's
# destination chain dying with its timer: a finaliser, a weakref callback, a
# ``__del__``), so it is pinned here, unsorted, as the retired oracle's
# rule, literally (measured against it until 8.end): the frozen walk's
# locals went when it returned (its snapshot list released its entries last
# to first; the loop variable, the last timer stepped, outlived it and went
# last).

def _release_order(impl, n, raise_at=None):
    """`n` due one-shots held only by a fresh manager of `impl`, each with a
    finaliser; one tick (whose ``raise_at``-th delivery raises). The order
    their finalisers run in, once the tick (and any traceback) is gone."""
    import weakref
    from engine.appc.events import TGEventManager
    from engine.core import ids
    from tests.helpers import event_posts
    create, manager_cls, _reset = diff._impl(impl)
    em = TGEventManager()
    mgr = manager_cls(em)
    order = []
    fired = []

    def add_event(ev, _orig):
        fired.append(ev)
        if len(fired) - 1 == raise_at:
            raise diff.HandlerError("delivery %d" % raise_at)

    for i in range(n):
        t = create()
        t.SetTimerStart(0.0)
        t.SetDelay(0.0)
        t.SetEvent(i)
        mgr.AddTimer(t)
        weakref.finalize(t, order.append, i)
        del t
    was = gc.isenabled()
    gc.disable()
    try:
        with event_posts.observing(add_event, em):
            try:
                mgr.tick(1.0)
            except diff.HandlerError:
                pass
        after = list(order)
    finally:
        if was:
            gc.enable()
    mgr._timers.clear()
    ids.unregister(em.GetObjID())
    return after, order


@pytest.mark.parametrize("n", [1, 2, 5, 9])
def test_a_walk_releases_its_timers_in_the_recorded_order(n):
    """Every timer is a one-shot that finishes, so the walk's snapshot is
    the last holder of each: they are freed in the oracle's order."""
    live, _ = _release_order("live", n)
    # The rule, literally: last to first, the last one stepped (n - 1) last
    # of all.
    assert live == list(range(n - 2, -1, -1)) + [n - 1], live


@pytest.mark.parametrize("raise_at", [0, 2, 4])
def test_an_aborted_walk_releases_its_timers_in_the_recorded_order(raise_at):
    """A delivery raises: the walk stops (T9), the timers not yet stepped
    stay in the table, the finished ones die. The oracle's went with its
    traceback, ours at once (spec §3.1, platform); the ORDER is the
    oracle's (recorded from it before 8.end): those stepped before the
    raising one, last to first, then the rest in table order."""
    live, live_all = _release_order("live", 6, raise_at)
    assert live == list(range(raise_at - 1, -1, -1)), live
    assert live_all == live + list(range(raise_at, 6)), live_all


def test_a_dying_table_releases_its_timers_in_insertion_order():
    """The timer table's dealloc releases its values in place, in the order
    `_timers.clear()` releases them (no container built: checkpoint A sweep
    A9a item 11)."""
    import weakref
    from engine.appc.events import TGEventManager
    from engine.core import ids
    create, manager_cls, _reset = diff._impl("live")
    em = TGEventManager()
    ids.unregister(em.GetObjID())
    mgr = manager_cls(em)
    order = []
    for i in range(6):
        t = create()
        t.SetTimerStart(100.0)
        t.SetDelay(0.0)
        t.SetEvent(i)
        mgr.AddTimer(t)
        weakref.finalize(t, order.append, i)
        del t
    table = mgr._timers
    del mgr
    gc.collect()
    assert order == [] and len(table) == 6      # the table alone holds them
    was = gc.isenabled()
    gc.disable()
    try:
        del table                               # its dealloc, not tp_clear
        assert order == [0, 1, 2, 3, 4, 5]
    finally:
        if was:
            gc.enable()
