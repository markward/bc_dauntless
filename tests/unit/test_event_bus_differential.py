"""The event-bus differential (native App layer Stage 4d, Task 1).

`tests/helpers/event_bus_oracle.py` is the frozen Python event bus;
`tests/helpers/event_bus_diff.py` drives seeded re-entrant op sequences and
the named cases below against any implementation in ``event_bus_diff.IMPLS``
and returns a comparable trace. Here the oracle is compared with ``live``
(whatever engine/appc/events.py runs today); later tasks make ``live`` the C
bus, and this file stays the authority (spec §2.1).

Seed count: ``DAUNTLESS_EVENT_BUS_SEEDS`` (default 300, the exit bar is
10,000), first seed ``DAUNTLESS_EVENT_BUS_SEED0`` (default 0).
"""
from __future__ import annotations

import os

import pytest

from tests.helpers import event_bus_diff as diff
from tests.helpers import event_bus_oracle as oracle


_SEEDS = int(os.environ.get("DAUNTLESS_EVENT_BUS_SEEDS", "300"))
_SEED0 = int(os.environ.get("DAUNTLESS_EVENT_BUS_SEED0", "0"))


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


# -- the oracle is the Python bus, verbatim -------------------------------

def test_oracle_bodies_match_the_python_still_in_events():
    """Every oracle body whose name events.py still defines in PYTHON is
    statement-for-statement the same (AST, docstrings included). A body
    replaced by C is skipped; a Python body changed without the oracle is a
    failure (the evolution rule in the oracle's docstring)."""
    checked, mismatched = oracle.compare_with_events()
    assert not mismatched, mismatched
    # Today nothing is in C yet: every body is checked.
    assert checked >= len(oracle.INSTALL_PLAN) - 1


def test_install_swaps_and_restores_exactly():
    from engine.appc import events
    before = oracle.snapshot_bindings()
    with oracle.installed():
        during = oracle.snapshot_bindings()
        assert events.TGEventManager.__dict__["_dispatch"] is not \
            before["TGEventManager._dispatch"]
        assert during["TGEventManager._dispatch"].__globals__ is events.__dict__
    assert oracle.snapshot_bindings() == before


# -- the fuzz differential --------------------------------------------------

def test_fuzz_is_deterministic_per_impl():
    """Two runs of one seed under one implementation agree: a difference
    between implementations is never harness noise."""
    for seed in range(_SEED0, _SEED0 + 20):
        _assert_same(diff.run(seed, "oracle"), diff.run(seed, "oracle"),
                     "oracle vs oracle, seed %d" % seed)


def test_fuzz_oracle_matches_live():
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        _assert_same(diff.run(seed, "oracle"), diff.run(seed, "live"),
                     "seed %d" % seed)


def test_fuzz_reaches_every_op():
    """The default seed range exercises every top-level op and every
    in-handler action at least once (coverage of spec §2.1)."""
    seen_ops, seen_actions = set(), set()
    for seed in range(_SEED0, _SEED0 + min(_SEEDS, 200)):
        trace = diff.run(seed, "live")
        for row in trace:
            if row[0] == "op":
                seen_ops.add(row[1])
            elif row[0] == "act":
                seen_actions.add(row[1])
    assert set(diff.OPS) <= seen_ops, set(diff.OPS) - seen_ops
    assert set(diff.ACTIONS) <= seen_actions, set(diff.ACTIONS) - seen_actions


# -- named cases ----------------------------------------------------------

@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_named_case_oracle_matches_live(name):
    _assert_same(diff.run_case(name, "oracle"), diff.run_case(name, "live"),
                 name)


def _calls(trace):
    return [r[1] for r in trace if r[0] == "call"]


def _calls_of(trace, label):
    """The handler calls made by the bus call recorded as `label`."""
    calls = []
    for r in trace:
        if r[0] == "call":
            calls.append(r[1])
        elif r[0] == "result":
            if r[1] == label:
                return calls
            calls = []
    raise AssertionError("no result %r" % label)


def test_rf1_set_destination_mid_dispatch_is_seen_by_later_filters():
    trace = diff.run_case("rf1_set_destination_mid_dispatch", "oracle")
    calls = _calls_of(trace, "AddEvent")
    # f0 retargets the event from X to Y; the X-filtered entry after it is
    # skipped, the Y-filtered ones (func and method) run.
    assert calls == ["_fz_bus_h.f0", "_fz_bus_h.f2", "Owner.m0"]
    # The same with Python getters: the destination is re-read per FILTERED
    # entry (spec R3), once up front for the destination step.
    assert _calls_of(trace, "AddEvent:spy") == calls
    first = [i for i, r in enumerate(trace) if r[0] == "result"][0]
    reads = [r[1] for r in trace[first + 1:] if r[0] in ("spy", "call")]
    assert reads == ["gd", "gt", "_fz_bus_h.f0", "gd", "gd", "_fz_bus_h.f2",
                     "gt", "gd", "Owner.m0", "gd"]


def test_rf1_bridge_handlers_shape():
    trace = diff.run_case("rf1_bridge_handlers_shape", "oracle")
    calls = _calls(trace)
    # The destination's handler retargets and forwards to the other object;
    # the broadcasts then see the new destination.
    assert calls == ["_fz_bus_h.f0", "_fz_bus_h.f1", "_fz_bus_h.f3"]


def test_rf2_removed_mid_dispatch_still_runs_unless_owner_died():
    calls = _calls_of(diff.run_case("rf2_remove_mid_dispatch", "oracle"),
                      "AddEvent")
    # f1 and m1 were removed by a handler of their own list's walk (they
    # run: snapshot); m2 was removed by f0, before the method list was
    # snapshotted (it does not).
    assert calls == ["_fz_bus_h.f0", "_fz_bus_h.f1", "Owner.m0", "Owner.m1"]
    calls = _calls(diff.run_case("rf2_removed_and_owner_died", "oracle"))
    assert calls == ["Owner.m0"]


def test_added_mid_dispatch_does_not_see_the_current_event():
    trace = diff.run_case("added_mid_dispatch", "oracle")
    # f0 adds f1 and m0 on the first post. The func list was snapshotted
    # before f0 ran, so f1 waits; the method list is snapshotted only after
    # the func walk, so m0 already runs.
    assert _calls_of(trace, "AddEvent") == ["_fz_bus_h.f0", "Owner.m0"]
    assert _calls_of(trace, "AddEvent:second") == [
        "_fz_bus_h.f0", "_fz_bus_h.f1", "Owner.m0"]


def test_rf3_destination_raise_propagates_and_skips_broadcasts():
    trace = diff.run_case("rf3_destination_raises", "oracle")
    assert _calls(trace) == ["_fz_bus_h.f0"]
    assert ("result", "AddEvent", "raise", "ValueError") in trace
    assert ("released", True) in trace


def test_rf3_broadcast_raise_is_logged_and_walk_continues():
    trace = diff.run_case("rf3_broadcast_raises", "oracle")
    assert _calls(trace) == ["_fz_bus_h.f0", "_fz_bus_h.f1",
                             "Owner.m0", "Owner.m1"]
    err = "".join(r[1] for r in trace if r[0] == "stderr")
    assert ("[events] broadcast handler '_fz_bus_h.f0' raised for event "
            "type 1001 — continuing") in err
    assert ("[events] broadcast handler 'Owner.m0' raised for event "
            "type 1001 — continuing") in err
    assert "ValueError: f0" in err and "KeyError: 'm0'" in err


def test_rf4_owner_freed_mid_walk_is_skipped_and_pruned():
    trace = diff.run_case("rf4_owner_freed_mid_walk", "oracle")
    assert _calls_of(trace, "AddEvent") == ["Owner.m0"]
    states = [r for r in trace if r[0] == "state"]
    # Pruned once during the walk: the dead owner's entry is gone.
    method = dict(states[0][1]["method"])
    assert [e[0] for e in method[1001]["entries"]] == ["W0"]


def test_rf4_owner_kept_alive_by_the_walk_until_it_moves_on():
    """The walk's own references (the owner and its bound method) keep an
    owner alive until the next entry is fetched: its second entry still
    runs after its first dropped the last outside reference."""
    trace = diff.run_case("rf4_owner_dropped_by_its_own_handler", "oracle")
    assert _calls_of(trace, "AddEvent") == ["Owner.m0", "Owner.m1",
                                            "Owner.m2"]
    assert _calls_of(trace, "AddEvent:after") == ["Owner.m2"]


def test_rf5_deep_chain_raises_recursion_error_never_crashes():
    trace = diff.run_case("rf5_deep_call_next_chain", "oracle")
    assert ("result", "ProcessEvent:short", "ok", None) in trace
    assert ("result", "ProcessEvent:deep", "raise", "RecursionError") in trace


def test_rf5_recursion_depth_class():
    """The longest CallNextHandler chain that completes under a fixed
    recursion limit is within a factor of two of the oracle's (the 'same
    depth class' of the plan's Review Focus 5; Python today is exact)."""
    ref = diff.max_chain_depth("oracle")
    got = diff.max_chain_depth("live")
    assert ref / 2 <= got <= ref * 2, (ref, got)


def test_getattr_suppresses_only_attribute_error():
    trace = diff.run_case("getattr_only_attribute_error", "oracle")
    assert ("result", "AddEvent:attr", "ok", None) in trace
    assert ("result", "AddEvent:key", "raise", "KeyError") in trace
    assert ("result", "ProcessEvent:key", "raise", "KeyError") in trace


def test_top_window_is_skipped_as_a_destination():
    trace = diff.run_case("top_window_skip", "oracle")
    assert _calls(trace) == ["_fz_bus_h.f0"]


def test_wrapper_walks_its_live_list():
    trace = diff.run_case("wrapper_live_list_walk", "oracle")
    assert _calls(trace) == ["Owner.m0", "Owner.m1"]


# -- the harness has teeth --------------------------------------------------

@pytest.mark.parametrize("mutant", sorted(diff.MUTANTS))
def test_differential_catches_mutant(mutant):
    """Each mutant (a one-line change to the oracle) is caught by the named
    cases or the first seeds: the differential is not vacuous."""
    assert diff.mutant_is_caught(mutant, seeds=range(_SEED0, _SEED0 + 60))


def test_no_state_left_behind():
    import gc
    import sys
    from engine.appc import events
    limit, gc_on = sys.getrecursionlimit(), gc.isenabled()
    tables = diff.table_objects()
    diff.run(_SEED0, "live")
    diff.run_case("rf5_deep_call_next_chain", "oracle")
    assert sys.getrecursionlimit() == limit
    assert gc.isenabled() == gc_on
    assert all(a is b for a, b in zip(diff.table_objects(), tables))
    assert events._freed_types == {} and events._freed_carry == {}
    assert "_fz_bus_h" not in sys.modules
    assert events._SWEEP_SMALL == 64 and events._PRUNE_FLOOR == 32
