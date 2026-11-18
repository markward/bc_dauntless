"""The timer differential (native App layer Stage 8, Task 8a.1).

`tests/helpers/timer_oracle.py` is the frozen Python timer managers (and
``_reset_timers``); `tests/helpers/timer_diff.py` drives seeded re-entrant op
sequences through them, or through ``live`` (whatever engine/appc/timers.py
and engine/host_loop.py run today), and returns a comparable trace. Here the
oracle is compared with ``live``; later 8a tasks make ``live`` C++, and this
file stays the authority (spec docs/superpowers/specs/2026-11-18-native-app-
stage8-timers-timeslice-proximity-design.md §2.2, §4).

Seed count: ``DAUNTLESS_TIMER_SEEDS`` (default 300, about 5 s; the spec's
§4 bar is 1,000-2,000, run by setting it), first seed
``DAUNTLESS_TIMER_SEED0`` (default 0).
"""
from __future__ import annotations

import gc
import inspect
import json
import os

from tests.helpers import timer_diff as diff
from tests.helpers import timer_oracle as oracle


_SEEDS = int(os.environ.get("DAUNTLESS_TIMER_SEEDS", "300"))
_SEED0 = int(os.environ.get("DAUNTLESS_TIMER_SEED0", "0"))

#: Bodies a later 8a task has replaced with C++ (``"Class.attr"`` or a
#: function name): no longer compared with the oracle's text. Empty today.
PORTED: set = set()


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


def test_a_run_restores_the_managers_and_gc():
    import App
    game, real = App.g_kTimerManager, App.g_kRealtimeTimerManager
    was = gc.isenabled()
    diff.run(_SEED0, "oracle", n_ops=50)
    diff.run(_SEED0, "live", n_ops=50)
    assert App.g_kTimerManager is game
    assert App.g_kRealtimeTimerManager is real
    assert gc.isenabled() == was
    assert gc.get_freeze_count() == 0


# -- the fuzz -------------------------------------------------------------

def test_fuzz_is_deterministic_per_impl():
    """Two runs of one seed under one implementation agree: a difference
    between implementations is never harness noise."""
    for seed in range(_SEED0, _SEED0 + 20):
        for impl in ("oracle", "live"):
            _assert_same(diff.run(seed, impl), diff.run(seed, impl),
                         "%s vs %s, seed %d" % (impl, impl, seed))


def test_fuzz_oracle_matches_live():
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        _assert_same(diff.run(seed, "oracle"), diff.run(seed, "live"),
                     "seed %d" % seed)


#: Seeds the reach is measured over (fixed: the minimums below keep their
#: meaning whatever DAUNTLESS_TIMER_SEEDS is).
_REACH_SEEDS = range(0, 100)

#: Situations the fuzz must reach, at least this often over _REACH_SEEDS.
#: Measured 2026-11-18 (Task 8a.1), each floor about a third of the count.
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


def test_record_writes_the_oracle_traces(tmp_path):
    path = tmp_path / "vectors.json"
    diff.record(str(path), range(2), n_ops=40)
    doc = json.loads(path.read_text())
    assert doc["n_ops"] == 40
    for seed in range(2):
        want = json.loads(json.dumps(diff.run(seed, "oracle", 40)))
        assert doc["seeds"][str(seed)] == want
