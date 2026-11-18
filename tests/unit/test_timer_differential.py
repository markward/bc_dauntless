"""The timer differential (native App layer Stage 8, Task 8a.1).

`tests/helpers/timer_oracle.py` is the frozen Python timer managers (and
``_reset_timers``); `tests/helpers/timer_diff.py` drives seeded re-entrant op
sequences through them, or through ``live`` (whatever engine/appc/timers.py
and engine/host_loop.py run today), and returns a comparable trace. Here the
oracle is compared with ``live``; later 8a tasks make ``live`` C++, and this
file stays the authority (spec docs/superpowers/specs/2026-11-18-native-app-
stage8-timers-timeslice-proximity-design.md §2.2, §4).

Seed count: ``DAUNTLESS_TIMER_SEEDS`` (default 300, about 5 s; the spec's
§4 bar is 1,000-2,000, run by setting it) for the plain mode,
``DAUNTLESS_TIMER_MODE_SEEDS`` (default 100) for ``gc_auto`` and
``real_bus`` (timer_diff's MODES), first seed ``DAUNTLESS_TIMER_SEED0``
(default 0).
"""
from __future__ import annotations

import gc
import gzip
import inspect
import json
import os
import sys

import pytest

from tests.helpers import timer_diff as diff
from tests.helpers import timer_oracle as oracle


_SEEDS = int(os.environ.get("DAUNTLESS_TIMER_SEEDS", "300"))
_SEED0 = int(os.environ.get("DAUNTLESS_TIMER_SEED0", "0"))
_MODE_SEEDS = int(os.environ.get("DAUNTLESS_TIMER_MODE_SEEDS", "100"))

#: Bodies a later 8a task has replaced with C++ (``"Class.attr"`` or a
#: function name): no longer compared with the oracle's text.
#:
#: Task 8a.3: the numbers moved into a native record and the timers into a
#: native table (native/src/host/timer_bindings.h), so the C method
#: descriptors replaced the getters, setters, ``_advance`` and the
#: manager's methods; both ``__init__`` bodies store the native objects; and
#: ``_reset_timers`` deletes through ``DeleteTimer`` (``_timers`` is a read
#: view whose one mutation is ``clear()``).
PORTED: set = {
    "TGTimer.__init__", "TGTimer.SetTimerStart", "TGTimer.GetTimerStart",
    "TGTimer.SetDelay", "TGTimer.GetDelay", "TGTimer.SetDuration",
    "TGTimer.GetDuration", "TGTimer._advance",
    "TGTimerManager.__init__", "TGTimerManager.AddTimer",
    "TGTimerManager.RemoveTimer", "TGTimerManager.DeleteTimer",
    "TGTimerManager.tick",
    "_reset_timers",
}


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


# -- the oracle is today's Python, verbatim ---------------------------------

def _bodies():
    from engine import host_loop
    from engine.appc import timers
    out = [("TGTimer_Create", timers.TGTimer_Create, oracle.TGTimer_Create),
           ("_reset_timers", host_loop._reset_timers, oracle._reset_timers)]
    for cls in ("TGTimer", "TGTimerManager"):
        live, frozen = getattr(timers, cls), getattr(oracle, cls)
        names = [n for n, v in vars(frozen).items()
                 if inspect.isfunction(v) and n != "get_time"]
        assert names, cls
        for n in names:
            out.append(("%s.%s" % (cls, n), vars(live).get(n), vars(frozen)[n]))
    return out


def test_oracle_bodies_match_the_python_still_in_the_engine():
    """While a body is still Python in the engine and not PORTED, the
    oracle's copy is its text, character for character."""
    compared = 0
    for name, live, frozen in _bodies():
        if name in PORTED:
            continue
        assert live is not None and inspect.isfunction(live), (
            "%s is no longer a Python function: add it to PORTED" % name)
        assert inspect.getsource(live) == inspect.getsource(frozen), name
        compared += 1
    assert compared == len(_bodies()) - len(PORTED)


def test_oracle_imports_nothing_it_replaces():
    src = inspect.getsource(oracle)
    assert "engine.appc.timers" not in src.replace(
        "engine/appc/timers.py", "")
    assert "import timers" not in src


@pytest.mark.parametrize("mode", diff.MODES)
def test_a_run_restores_the_managers_gc_and_registry(mode):
    import App
    from engine.core import ids
    game, real = App.g_kTimerManager, App.g_kRealtimeTimerManager
    was, threshold, err = gc.isenabled(), gc.get_threshold(), sys.stderr
    strong = len(ids._registry)
    for impl in ("oracle", "live"):
        diff.run(_SEED0, impl, n_ops=80, mode=mode)
    assert App.g_kTimerManager is game
    assert App.g_kRealtimeTimerManager is real
    assert gc.isenabled() == was
    assert gc.get_threshold() == threshold
    assert gc.get_freeze_count() == 0
    assert sys.stderr is err
    assert diff._HANDLER_MODULE not in sys.modules
    assert len(ids._registry) == strong     # real_bus's managers released


# -- the fuzz -------------------------------------------------------------

@pytest.mark.parametrize("mode", diff.MODES)
def test_fuzz_is_deterministic_per_impl(mode):
    """Two runs of one seed under one implementation agree: a difference
    between implementations is never harness noise."""
    for seed in range(_SEED0, _SEED0 + 15):
        for impl in ("oracle", "live"):
            _assert_same(diff.run(seed, impl, mode=mode),
                         diff.run(seed, impl, mode=mode),
                         "%s vs %s, %s, seed %d" % (impl, impl, mode, seed))


def test_fuzz_oracle_matches_live():
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        _assert_same(diff.run(seed, "oracle"), diff.run(seed, "live"),
                     "seed %d" % seed)


def test_fuzz_oracle_matches_live_gc_auto():
    """Review M1: automatic gc on at threshold 1, so a walk that lets the
    collector run while it takes its snapshot (an armed _Deleter's
    DeleteTimer) differs."""
    for seed in range(_SEED0, _SEED0 + _MODE_SEEDS):
        _assert_same(diff.run(seed, "oracle", mode="gc_auto"),
                     diff.run(seed, "live", mode="gc_auto"),
                     "gc_auto, seed %d" % seed)


def test_fuzz_oracle_matches_live_real_bus():
    """Review L1: delivery through a real TGEventManager (the native bus)."""
    for seed in range(_SEED0, _SEED0 + _MODE_SEEDS):
        _assert_same(diff.run(seed, "oracle", mode="real_bus"),
                     diff.run(seed, "live", mode="real_bus"),
                     "real_bus, seed %d" % seed)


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
        diff.run(seed, "oracle", reach=reach)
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
        diff.run(seed, "oracle", reach=reach, mode="gc_auto")
    short = {k: (reach.get(k, 0), floor)
             for k, floor in _GC_AUTO_FLOORS.items()
             if reach.get(k, 0) < floor}
    assert not short, short


# -- recorded vectors (spec §4) ---------------------------------------------
#
# tests/fixtures/timer_vectors.json.gz is the ORACLE's trace over seeds
# chosen by coverage (timer_diff.vector_seeds), in every mode, so the native
# timers stay pinned once the oracle is retired (8.end). Gzipped
# deterministically (mtime 0, no file name: controller ruling, 8a.4 review),
# so a re-recording is byte-identical. Re-record, from the project root, with
#
#     uv run python -m tests.helpers.timer_diff --record \
#         tests/fixtures/timer_vectors.json.gz
#
# (or DAUNTLESS_TIMER_RECORD=1 on the drift test). Never hand-edit it. The
# gc_auto vectors depend on when CPython's collector runs at threshold
# (1, 1, 1): re-record on a Python change (spec §4).

_VECTORS = (os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "fixtures", "timer_vectors.json.gz"))

#: Each situation key (_REACH_FLOORS; _GC_AUTO_FLOORS under gc_auto) is
#: reached at least this often by each mode's recorded vectors (measured
#: 2026-11-18: the least was 2).
_VECTOR_SITUATION_FLOOR = 2


def _vectors_bytes():
    with open(_VECTORS, "rb") as f:
        return f.read()


def test_the_vector_file_is_what_the_oracle_records():
    """The drift test: byte for byte a fresh recording from the oracle (so
    it goes with the oracle at 8.end), and a recording is repeatable."""
    fresh = diff.dump_vectors(diff.record_vectors())
    if os.environ.get("DAUNTLESS_TIMER_RECORD") == "1":
        with open(_VECTORS, "wb") as f:
            f.write(fresh)
    assert _vectors_bytes() == fresh, (
        "timer_vectors.json.gz drifted from the oracle: re-record it (above)")
    assert diff.dump_vectors(diff.record_vectors()) == fresh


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
        diff.run(v["seed"], "oracle", doc["n_ops"], reach=by_mode[v["mode"]],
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
            diff.run(seed, "oracle", doc["n_ops"], reach=r, mode=mode)
            want |= set(r)
        assert want <= set(reach), (mode, sorted(want - set(reach)))


def test_the_live_engine_replays_every_vector():
    doc = diff.load_vectors(_VECTORS)
    for v in doc["vectors"]:
        expected, actual = diff.replay_vector(v, doc["n_ops"])
        where = diff.first_difference(expected, actual)
        assert where is None, "%s seed %d: %s" % (v["mode"], v["seed"], where)


def test_record_writes_the_oracle_vectors(tmp_path):
    path = tmp_path / "vectors.json.gz"
    assert diff.main(["--record", str(path), "--ops", "20"]) == 0
    assert path.read_bytes() == diff.dump_vectors(diff.record_vectors(20))
    doc = diff.load_vectors(str(path))
    v = doc["vectors"][0]
    assert v["trace"] == json.loads(json.dumps(
        diff.run(v["seed"], "oracle", 20, mode=v["mode"])))


# -- the order a walk's timers are released in (8a.3 review M1) -------------
#
# timer_diff sorts the ``del`` rows of one batch (a collection's finaliser
# order is the collector's), so the fuzz cannot see the ORDER in which a
# walk releases its snapshot. It is SDK-visible all the same (an event's
# destination chain dying with its timer: a finaliser, a weakref callback, a
# ``__del__``), so it is pinned here, unsorted, against the oracle: the
# frozen walk's locals go when it returns (its snapshot list releases its
# entries last to first; the loop variable, the last timer stepped, outlives
# it and goes last).

def _release_order(impl, n, raise_at=None):
    """`n` due one-shots held only by a fresh manager of `impl`, each with a
    finaliser; one tick (whose ``raise_at``-th delivery raises). The order
    their finalisers run in, once the tick (and any traceback) is gone."""
    import weakref
    create, manager_cls, _reset = diff._impl(impl)
    mgr = manager_cls(diff._EventManager("G"))
    order = []
    fired = []

    def add_event(ev):
        fired.append(ev)
        if len(fired) - 1 == raise_at:
            raise diff.HandlerError("delivery %d" % raise_at)

    mgr._event_manager.AddEvent = add_event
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
        try:
            mgr.tick(1.0)
        except diff.HandlerError:
            pass
        after = list(order)
    finally:
        if was:
            gc.enable()
    mgr._timers.clear()
    return after, order


@pytest.mark.parametrize("n", [1, 2, 5, 9])
def test_a_walk_releases_its_timers_in_the_oracles_order(n):
    """Every timer is a one-shot that finishes, so the walk's snapshot is
    the last holder of each: live and oracle free them in the same order."""
    live, _ = _release_order("live", n)
    frozen, _ = _release_order("oracle", n)
    # The rule, literally (it outlives the oracle): last to first, the last
    # one stepped (n - 1) last of all.
    assert frozen == list(range(n - 2, -1, -1)) + [n - 1], frozen
    assert live == frozen, (live, frozen)


@pytest.mark.parametrize("raise_at", [0, 2, 4])
def test_an_aborted_walk_releases_its_timers_in_the_oracles_order(raise_at):
    """A delivery raises: the walk stops (T9), the timers not yet stepped
    stay in the table, the finished ones die. The oracle's go with its
    traceback, ours at once (spec §3.1, platform); the ORDER is the same."""
    live, live_all = _release_order("live", 6, raise_at)
    frozen, frozen_all = _release_order("oracle", 6, raise_at)
    assert live == frozen, (live, frozen)
    assert live_all == frozen_all, (live_all, frozen_all)
