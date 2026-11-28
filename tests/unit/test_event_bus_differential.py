"""The event-bus differential (native App layer Stage 4d, Task 1).

`tests/helpers/event_bus_oracle.py` is the frozen Python event bus;
`tests/helpers/event_bus_diff.py` drives seeded re-entrant op sequences and
the named cases below against any implementation in ``event_bus_diff.IMPLS``
and returns a comparable trace. The oracle's traces are recorded vectors
(tests/helpers/event_bus_vectors.py, C runtime phase 2 hygiene slice 2.2):
``live`` (the C bus) is held to them, and a recording run
(``DAUNTLESS_CONTRACT_RECORD=event_bus_vectors.json.gz``) runs both arms.

Seeds: the 300 of ``event_bus_vectors.SEEDS`` (fixed, recorded).
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import event_bus_diff as diff
from tests.helpers import event_bus_oracle as oracle
from tests.helpers import event_bus_vectors as ebv


_SEED0 = ebv.SEEDS[0]


_ROOT = Path(__file__).resolve().parents[2]

#: The named cases that build chains thousands of hops deep. They run only
#: in a child interpreter (`_in_subprocess`), as does max_chain_depth.
_DEEP_CASES = ("rf5_deep_call_next_chain", "rf5_deep_unresolvable_chain")


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


def _in_subprocess(code):
    """Run `code` in a fresh interpreter with faulthandler on and return its
    stdout's last line (our design, Task 1 re-review). A deep chain that
    overflows the native C stack then kills that child, which fails this
    test with the fatal-error dump, instead of killing the pytest runner."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(_ROOT), str(_ROOT / "build" / "python")]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    r = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", textwrap.dedent(code)],
        cwd=_ROOT, env=env, capture_output=True, text=True, timeout=600)
    lines = r.stdout.strip().splitlines()
    assert r.returncode == 0 and lines, (
        "rc=%d\nstdout:\n%s\nstderr:\n%s"
        % (r.returncode, r.stdout[-4000:], r.stderr[-4000:]))
    return lines[-1]


# -- the oracle is the Python bus, verbatim -------------------------------

def test_oracle_bodies_match_the_python_still_in_events():
    """Every oracle body whose name events.py still defines in PYTHON is
    statement-for-statement the same (AST, docstrings included). A body
    replaced by C is skipped; a Python body changed without the oracle is a
    failure (the evolution rule in the oracle's docstring)."""
    checked, mismatched = oracle.compare_with_events()
    assert not mismatched, mismatched
    # Every body not yet in C is checked; the ported ones are PORTED.
    assert oracle.PORTED == set(_IN_C)
    assert checked == len(oracle.INSTALL_PLAN) - len(_IN_C)


#: INSTALL_PLAN entries whose events.py body is now C ("Owner.attr" ->
#: what method_getter_target reports for the descriptor, or None for a
#: body deleted outright). Task 2: the instance chain; Task 3: AddEvent;
#: Task 4: registration; Task 5: the tables.
_IN_C = {
    "TGEventHandlerObject.ProcessEvent":
        "fixed:TGEventHandlerObject.ProcessEvent",
    "TGEventHandlerObject._invoke_next_handler": None,
    "TGEventHandlerObject.CallNextHandler":
        "fixed:TGEventHandlerObject.CallNextHandler",
    "TGPythonInstanceWrapper.ProcessEvent":
        "fixed:TGPythonInstanceWrapper.ProcessEvent",
    # The wrapper's own entry binds the same C function (C runtime phase 2
    # Task 6: an id names its own class's entry).
    "TGPythonInstanceWrapper.CallNextHandler":
        "fixed:TGPythonInstanceWrapper.CallNextHandler",
    # Task 3: AddEvent and the dispatch it runs (the freed-owner sweep and
    # the drop are C helpers of it, no longer methods).
    "TGEventManager.AddEvent": "fixed:TGEventManager.AddEvent",
    "TGEventManager._dispatch": None,
    "TGEventManager._sweep_freed_owners": None,
    "TGEventManager._drop_dead_method_handlers": None,
    # Task 4: handler registration and removal; the module helpers only
    # they called are inlined into them (C) and deleted ("events.<name>").
    "TGEventManager.AddBroadcastPythonFuncHandler":
        "fixed:TGEventManager.AddBroadcastPythonFuncHandler",
    "TGEventManager.AddBroadcastPythonMethodHandler":
        "fixed:TGEventManager.AddBroadcastPythonMethodHandler",
    "TGEventManager.RemoveBroadcastHandler":
        "fixed:TGEventManager.RemoveBroadcastHandler",
    "events._owner_gone": None,
    "events._weak_filter": None,
    "events._filter_dead": None,
    "events._handler_dead": None,
    "events._dedupe_of": None,
    # Task 5: the tables are C++'s; the instance registrations are C over
    # them, and the dedupe-index helpers are inlined (deleted from events).
    "TGEventHandlerObject.AddPythonFuncHandlerForInstance":
        "fixed:TGEventHandlerObject.AddPythonFuncHandlerForInstance",
    "TGEventHandlerObject.RemoveHandlerForInstance":
        "fixed:TGEventHandlerObject.RemoveHandlerForInstance",
    "TGEventHandlerObject.RemoveAllInstanceHandlers":
        "fixed:TGEventHandlerObject.RemoveAllInstanceHandlers",
    "TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance":
        "fixed:TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance",
    "events._reindex": None,
    "events._handler_key": None,
    "events._filter_target": None,
    # T20 slice 20-L: the C bus's rule for an event's getters (the oracle's
    # _app_event_call), never a body of events.py.
    "events._app_event_call": None,
    # Fix round 1 (Ruling T20-33): the stock wrapper bodies, inline.
    "events._stock_get_py_wrapper": None,
    "events._stock_owner_gone": None,
}


def test_live_bus_runs_the_ported_bodies_in_c():
    """`live` is the C bus for every ported body (so the differential below
    compares C with the oracle): a C method descriptor bound to its fixed
    function on its own class, or (a helper) gone from events.py."""
    import _dauntless_host as _h
    from engine.appc import events
    for key, reads in _IN_C.items():
        owner, attr = key.split(".")
        cls = events if owner == "events" else getattr(events, owner)
        cur = vars(cls).get(attr)
        if reads is None:
            assert cur is None, key
            continue
        assert _h.method_getter_target(cur) == (cls, attr, reads), key


def test_an_instance_shadow_of_a_manager_method_is_refused():
    """A bound AddEvent left on the manager INSTANCE (what an instance-level
    monkeypatch's undo leaves) would hide the oracle's class-level AddEvent,
    so the differential would compare the live bus with itself: refused."""
    import App
    mgr = App.g_kEventManager
    # Nothing left behind by an earlier test (tests/conftest.py drops it).
    assert diff.shadowed_manager_methods() == []
    mgr.AddEvent = mgr.AddEvent
    try:
        assert diff.shadowed_manager_methods() == ["AddEvent"]
        with pytest.raises(AssertionError, match="shadows"):
            diff.run(_SEED0, "oracle")
    finally:
        del vars(mgr)["AddEvent"]
    assert diff.shadowed_manager_methods() == []


def test_install_swaps_and_restores_exactly():
    from engine.appc import events
    before = oracle.snapshot_bindings()
    with oracle.installed():
        during = oracle.snapshot_bindings()
        assert events.TGEventManager.__dict__["_dispatch"] is not \
            before["TGEventManager._dispatch"]
        assert during["TGEventManager._dispatch"].__globals__ is events.__dict__
    assert oracle.snapshot_bindings() == before


#: The engine's ProcessEvent overrides (recon "events.py today"): ordinary
#: Python methods that win over the C chain, and reach it through super().
_OVERRIDES = (
    ("engine.appc.actions", "TGAction"),
    ("engine.appc.actions", "TGSequence"),
    ("engine.appc.actions", "TGActionManager"),
    ("engine.appc.characters", "CharacterClass"),
    ("engine.appc.windows", "_STStylizedWindow"),
    ("engine.appc.tg_ui.st_widgets", "STWarpButton"),
)


@pytest.mark.parametrize("module, qualname", _OVERRIDES)
def test_process_event_overrides_still_win(module, qualname):
    import importlib
    import types
    cls = getattr(importlib.import_module(module), qualname)
    fn = cls.ProcessEvent
    assert isinstance(fn, types.FunctionType), fn
    assert fn.__qualname__ == qualname + ".ProcessEvent"


def test_ship_class_overrides_with_its_own_c_method():
    """C runtime phase 2 Task 13: ShipClass.ProcessEvent (the alert step) is
    a C method of the ship family's table, still its own override of the
    TGEventHandlerObject chain's."""
    import _dauntless_host as _h
    from engine.appc.events import TGEventHandlerObject
    from engine.appc.ships import ShipClass
    mine = vars(ShipClass)["ProcessEvent"]
    assert type(mine).__name__ == "method_descriptor"
    assert mine is not vars(TGEventHandlerObject)["ProcessEvent"]
    assert "ProcessEvent" in dict(_h.method_table("ShipClass"))


def test_an_override_is_called_and_reaches_the_c_chain_through_super():
    """TGAction's override runs (it consumes its deferred-complete event
    itself) and hands every other event to the C chain with super()."""
    import sys as _sys
    from engine.appc import actions, events
    mod = type(_sys)("_fz_override_probe")
    ran = []
    mod.h = lambda obj, ev: ran.append(("h", obj))
    _sys.modules[mod.__name__] = mod
    try:
        action = actions.TGAction()
        action.AddPythonFuncHandlerForInstance(1001, mod.__name__ + ".h")
        ev = events.TGEvent()
        ev.SetEventType(1001)
        action.ProcessEvent(ev)
        assert ran == [("h", action)]
        assert ev._chain_passed is False
        done = []
        action.Completed = lambda: done.append(True)
        ev2 = events.TGEvent()
        ev2.SetEventType(actions._ET_ACTION_DEFERRED_COMPLETE)
        action.ProcessEvent(ev2)
        assert done == [True] and ran == [("h", action)]
    finally:
        _sys.modules.pop(mod.__name__, None)


# -- the fuzz differential --------------------------------------------------

def test_fuzz_is_deterministic_per_impl():
    """Two runs of one seed under one implementation agree: a difference
    between implementations is never harness noise."""
    for seed in range(_SEED0, _SEED0 + 20):
        _assert_same(diff.run(seed, "oracle"), diff.run(seed, "oracle"),
                     "oracle vs oracle, seed %d" % seed)


def test_fuzz_oracle_matches_live():
    """Each recorded seed's trace (the oracle's) is today's C trace."""
    for seed in ebv.SEEDS:
        ebv.hold_seed(seed, reference=lambda s=seed: diff.run(s, "oracle"))


def test_oracle_matches_live_under_a_forced_tag_failure():
    """With every type version tag 0 (instance_dict.h's probe-failure path,
    forced: TEST ONLY) the bus's per-type memo (the event getters' C
    functions) never hits and decides afresh on every call; the answers
    stay the oracle's (Stage 4d Task 6)."""
    _h = pytest.importorskip("_dauntless_host")
    _h._type_tag_force_fail(True)
    try:
        assert _h.type_tag_probe() is False
        for seed in ebv.TAG_FAIL_SEEDS:
            ebv.hold_seed(seed,
                          reference=lambda s=seed: diff.run(s, "oracle"))
        for name in sorted(set(diff.CASES) - set(_DEEP_CASES)):
            ebv.hold_case(name, reference=lambda n=name:
                          diff.run_case(n, "oracle"))
    finally:
        _h._type_tag_force_fail(False)
    assert _h.type_tag_probe() is True


#: Seeds the reach floors below are measured over (fixed, so the floors
#: keep their meaning).
_REACH_SEEDS = range(0, 300)

#: Minimum counts over _REACH_SEEDS. Measured 2026-11-15 (fix round 1); each
#: floor is about 40% of the measured count, so a change that starves a path
#: fails here instead of quietly thinning the differential.
_TRACE_FLOORS = {
    "handler calls": 2500,
    "act free_owner": 70,          # owner freed mid-walk
    "act free_filter": 70,         # filter freed mid-walk
    "act set_destination": 150,    # SetDestination mid-dispatch
    "act remove": 140,             # removal mid-dispatch
    "act register": 140,           # registration mid-dispatch
    "act nested_post": 100,        # nested AddEvent
    "act repost_current": 50,
    "act nested_passes": 30,
    "act process_other": 80,       # ProcessEvent on another object
    "act outside_drop": 40,        # ai_teardown's drop mid-dispatch
    "act outside_insert_first": 25,
    "states with _freed_carry": 15,
    "states with _freed_types": 3,
    "stderr logged": 50,
    "id reuse reborn": 100,
}
_ORACLE_FLOORS = {
    "stale_dedupe": 70,
    "registration_prune": 700,
    "remove_keeps_index": 100,
    "func_prune_dead_filter": 150,
    "method_prune": 70,
    "sweep_drop": 12,
    "sweep_carry": 2,
    "sweep_no_list": 1,
    "handler_key_dead_filter": 1,
    "freed_recorded": 180,
    "chain_skip_unresolvable": 15,
    "chain_ran_to_end": 40,
    "func_failure_logged": 20,
    "method_failure_logged": 25,
    "weak_filter_strong": 30,
    "owner_not_weakrefable": 300,
}


def _trace_counts(seeds):
    counts = dict.fromkeys(_TRACE_FLOORS, 0)
    ops, actions, silent = set(), set(), 0
    for seed in seeds:
        calls = 0
        for row in diff.run(seed, "live"):
            kind = row[0]
            if kind == "call":
                calls += 1
            elif kind == "op":
                ops.add(row[1])
            elif kind == "act":
                actions.add(row[1])
                key = "act " + row[1]
                if key in counts:
                    counts[key] += 1
            elif kind == "state":
                counts["states with _freed_carry"] += bool(row[4])
                counts["states with _freed_types"] += bool(row[3])
            elif kind == "stderr":
                counts["stderr logged"] += 1
            elif kind == "id_reuse" and len(row) == 3 and row[2] != "alive":
                counts["id reuse reborn"] += 1
        counts["handler calls"] += calls
        silent += calls == 0
    return counts, ops, actions, silent


def test_fuzz_reach():
    """The fuzz reaches populated dispatch: every op and in-handler action,
    the re-entrant paths in volume (floors above), and few seeds that call
    no handler at all."""
    counts, ops, actions, silent = _trace_counts(_REACH_SEEDS)
    assert set(diff.OPS) <= ops, set(diff.OPS) - ops
    assert set(diff.ACTIONS) <= actions, set(diff.ACTIONS) - actions
    low = {k: (counts[k], floor) for k, floor in _TRACE_FLOORS.items()
           if counts[k] < floor}
    assert not low, low
    assert silent <= len(_REACH_SEEDS) // 20, silent


def test_fuzz_reaches_the_bus_branches():
    """Branch reach, counted by tracing the ORACLE's lines (frozen, so the
    counts mean the same after the C ports)."""
    counts = diff.oracle_reach(seeds=_REACH_SEEDS)
    low = {k: (counts[k], floor) for k, floor in _ORACLE_FLOORS.items()
           if counts[k] < floor}
    assert not low, low


def test_every_marked_branch_is_reached_by_fuzz_or_a_named_case():
    fuzz = diff.oracle_reach(seeds=range(0, 60))
    cases = diff.oracle_reach(cases=sorted(diff.CASES))
    missed = [k for k in diff.ORACLE_MARKERS if not fuzz[k] and not cases[k]]
    assert not missed, missed


# -- named cases ----------------------------------------------------------

@pytest.mark.parametrize("name", sorted(set(diff.CASES) - set(_DEEP_CASES)))
def test_named_case_oracle_matches_live(name):
    ebv.hold_case(name, reference=lambda: diff.run_case(name, "oracle"))


@pytest.mark.parametrize("name", _DEEP_CASES)
def test_deep_case_oracle_matches_live_in_a_subprocess(name):
    """The deep case's recorded trace is the C's, held in a child
    interpreter (which records it too, in a recording run: the record
    variable is inherited)."""
    out = _in_subprocess("""
        from tests.helpers import event_bus_diff as diff
        from tests.helpers import event_bus_vectors as ebv
        try:
            ebv.hold_case(%r, reference=lambda: diff.run_case(%r, "oracle"))
        except AssertionError as e:
            print(repr(str(e)[:3000]).replace("\\n", " "))
        else:
            print("OK")
    """ % (name, name))
    assert out == "OK", out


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
    # The same with Python getters: the destination is still re-read per
    # FILTERED entry (spec R3: the same calls), through TGEvent's C getter --
    # the subclass's getters are never asked by the bus (T20 slice 20-L,
    # Ruling T20-25 L-3 (a)): no spy read between the calls.
    assert _calls_of(trace, "AddEvent:spy") == calls
    first = [i for i, r in enumerate(trace) if r[0] == "result"][0]
    reads = [r[1] for r in trace[first + 1:] if r[0] in ("spy", "call")]
    assert reads == calls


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
    assert ("result", "AddEvent", "raise", "ValueError", "dest") in trace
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


def test_walk_locals_live_with_a_propagating_exception():
    """The oracle keeps a dispatch's locals alive with a propagating
    exception's traceback (its frame object holds them), so the bus's C
    walk must too (fuzz seed 7124 found the difference)."""
    trace = diff.run_case("walk_locals_live_with_a_propagating_exception",
                          "oracle")
    assert ("result", "AddEvent", "raise", "_Abort", "m0") in trace
    states = [r for r in trace if r[0] == "state"]
    entries = [dict(s[1]["method"])[1001]["entries"] for s in states]
    assert entries == [[("W0", "m0", ("w", "X0"))],      # held by the walk
                       [("W0", "m0", ("w", "dead"))]]    # freed with it


_DEEP_RESULTS = """
    from tests.helpers import event_bus_diff as diff
    trace = diff.run_case(%r, %r)
    print(repr([r for r in trace if r[0] == "result"]))
"""


@pytest.mark.parametrize("impl", ["oracle", "live"])
def test_rf5_deep_chain_raises_recursion_error_never_crashes(impl):
    results = _in_subprocess(_DEEP_RESULTS % ("rf5_deep_call_next_chain",
                                              impl))
    assert "('result', 'ProcessEvent:short', 'ok', None)" in results
    assert ("('result', 'ProcessEvent:deep', 'raise', 'RecursionError', "
            "None)") in results


@pytest.mark.parametrize("impl", ["oracle", "live"])
def test_rf5_deep_unresolvable_chain_raises_recursion_error(impl):
    """3000 skipped names: the oracle recurses once per skip (no handler
    frame), so the C skip must hit the limit too, never the C stack."""
    results = _in_subprocess(_DEEP_RESULTS % ("rf5_deep_unresolvable_chain",
                                              impl))
    assert "('result', 'ProcessEvent:short', 'ok', None)" in results
    assert ("('result', 'ProcessEvent:deep', 'raise', 'RecursionError', "
            "None)") in results


@pytest.mark.parametrize("unresolvable", [False, True],
                         ids=["call-next", "unresolvable"])
def test_rf5_recursion_depth_class(unresolvable):
    """The longest chain that completes under a fixed recursion limit is
    within a factor of two of the oracle's (our reading of the plan's
    'same depth class', Review Focus 5); Python today is exact. Probed in a
    child interpreter (`_in_subprocess`).

    Platform: on CPython 3.11 Py_EnterRecursiveCall shares the Python
    recursion limit, so a C hop and a Python frame count alike. From 3.12
    C recursion has its own limit, and this ratio reads differently."""
    out = _in_subprocess("""
        from tests.helpers import event_bus_diff as diff
        print(diff.max_chain_depth("oracle", unresolvable=%r),
              diff.max_chain_depth("live", unresolvable=%r))
    """ % (unresolvable, unresolvable))
    frozen, got = (float(x) for x in out.split())
    kind = ebv.CHAIN_KINDS[int(unresolvable)]
    # The oracle's depth is the recorded vector's (rule (b)).
    ref = ebv.oracle_value(ebv.chain_case(kind),
                           reference=lambda: int(frozen))
    assert ref / 2 <= got <= ref * 2, (ref, got)


@pytest.mark.skipif(
    sys.version_info >= (3, 12),
    reason="platform: from CPython 3.12 Py_EnterRecursiveCall counts C "
           "recursion against its own limit, so the C bus's nested-post depth "
           "no longer reads against the Python frame limit (rf5's ratio test "
           "still bounds it)")
def test_nested_add_event_depth_matches_the_oracle_at_the_default_limit():
    """AddEvent nested in AddEvent (a broadcast handler posting the next
    event) reaches the same depth as the oracle under the interpreter's own
    default recursion limit (Task 3 review M4). Each nested post costs the
    C bus one AddEvent descriptor call and one _dispatch Depth, the oracle
    its two frames, and the handler's frame is the same Python frame, so on
    CPython 3.11 the counts agree exactly (measured 199/199 at the default
    limit of 1000). Probed in a child interpreter (rf5 style, faulthandler
    on): a C stack overflow fails this test instead of killing the runner.

    Platform: from 3.12 Py_EnterRecursiveCall counts C recursion separately
    and this equality reads differently."""
    out = _in_subprocess("""
        import sys
        from tests.helpers import event_bus_diff as diff
        print(sys.getrecursionlimit(), diff.max_nested_post_depth("oracle"),
              diff.max_nested_post_depth("live"))
    """)
    limit, ref, got = out.split()
    assert limit == "1000", limit           # the interpreter default
    assert ref != "inf" and got == ref, (ref, got)
    # The oracle's depth is the recorded vector's, and the C's equals it.
    ebv.hold_value(ebv.NESTED_POST, int(got),
                   reference=lambda: int(ref))


#: A traceback reaching a frame of the C bus (keep_locals_with_traceback)
#: when events.__file__ is not valid UTF-8 (a non-UTF-8 install path on
#: Linux arrives with lone surrogates under surrogateescape).
_NON_UTF8_FILE = """
    import traceback
    from engine.appc import events

    class Dest(events.TGEventHandlerObject):
        def ProcessEvent(self, ev):
            raise ValueError("dest")

    events.__file__ = %r
    mgr = events.TGEventManager()
    ev = events.TGEvent()
    ev.SetEventType(1001)
    ev.SetDestination(Dest())
    try:
        mgr.AddEvent(ev)
    except ValueError as e:
        frames = [(f.filename, f.name, f.lineno)
                  for f in traceback.extract_tb(e.__traceback__)]
        print(ascii(frames[1]))
"""


@pytest.mark.parametrize("path, shown", [
    # surrogateescape round-trips: the frame is filed under __file__ itself.
    ("/install/\udcff/engine/appc/events.py",
     "/install/\udcff/engine/appc/events.py"),
    # not encodable at all: the fallback name.
    ("/install/\ud800/engine/appc/events.py", "<event_bus>"),
])
def test_bus_frame_survives_a_non_utf8_events_file(path, shown):
    out = _in_subprocess(_NON_UTF8_FILE % path)
    assert out == ascii((shown, "_dispatch", 0)), out


class _Signatures:
    """Python defs with the C bus methods' signatures; each gets the C
    method's qualified name below, so a TypeError from binding arguments
    must read exactly as CPython's for them (Task 4 review probe)."""

    def AddBroadcastPythonFuncHandler(self, event_type, dest,
                                      qualified_name, *extra):
        pass

    def AddBroadcastPythonMethodHandler(self, event_type, wrapper,
                                        method_name, target=None):
        pass

    def RemoveBroadcastHandler(self, event_type, dest_or_wrapper,
                               qualified_name_or_method, target=None):
        pass

    def RemoveBroadcastHandlersIf(self, funcs=None, methods=None):
        pass

    def AddPythonFuncHandlerForInstance(self, event_type, qualified_name):
        pass

    def RemoveHandlerForInstance(self, event_type, qualified_name):
        pass

    def AddOldestPythonFuncHandlerForInstance(self, event_type,
                                              qualified_name):
        pass

    def AddPythonMethodHandlerForInstance(self, event_type, method_name):
        pass


_SIGNATURE_OWNER = {
    "AddBroadcastPythonFuncHandler": "TGEventManager",
    "AddBroadcastPythonMethodHandler": "TGEventManager",
    "RemoveBroadcastHandler": "TGEventManager",
    "RemoveBroadcastHandlersIf": "TGEventManager",
    "AddPythonFuncHandlerForInstance": "TGEventHandlerObject",
    "RemoveHandlerForInstance": "TGEventHandlerObject",
    "AddOldestPythonFuncHandlerForInstance": "TGEventHandlerObject",
    "AddPythonMethodHandlerForInstance": "TGPythonInstanceWrapper",
}
for _name, _owner in _SIGNATURE_OWNER.items():
    vars(_Signatures)[_name].__qualname__ = "%s.%s" % (_owner, _name)

_BIND_CALLS = [
    ("AddBroadcastPythonFuncHandler", (), {}),
    ("AddBroadcastPythonFuncHandler", (1,), {}),
    ("AddBroadcastPythonFuncHandler", (1, None), {}),
    ("AddBroadcastPythonFuncHandler", (1,), {"dest": None, "bogus": 2}),
    ("AddBroadcastPythonFuncHandler", (1, None, "x"), {"dest": None}),
    ("AddBroadcastPythonFuncHandler", (1, None, "x"), {"self": None}),
    ("AddBroadcastPythonFuncHandler", (1, None, "x"), {"extra": 3}),
    ("AddBroadcastPythonFuncHandler", (1,),
     {"qualified_name": "x", "dest": None}),
    ("AddBroadcastPythonFuncHandler", (1, None, "x", None, 5), {}),
    ("AddBroadcastPythonMethodHandler", (1, None, "m", None, 5), {}),
    ("AddBroadcastPythonMethodHandler", (1, None), {}),
    ("AddBroadcastPythonMethodHandler", (), {"wrapper": None}),
    ("AddBroadcastPythonMethodHandler", (1, None, "m", None, 5),
     {"target": 3}),
    ("AddBroadcastPythonMethodHandler", (1,),
     {"method_name": "m", "wrapper": None, "target": None}),
    ("RemoveBroadcastHandler", (1, None, "m", None, 5, 6), {}),
    ("RemoveBroadcastHandler", (1,), {}),
    ("RemoveBroadcastHandler", (1,),
     {"qualified_name_or_method": "x", "dest_or_wrapper": None}),
    ("RemoveBroadcastHandlersIf", (None, None, None), {}),
    ("RemoveBroadcastHandlersIf", (None,), {"funcs": None}),
    ("RemoveBroadcastHandlersIf", (), {"methods": None, "bogus": 1}),
    ("RemoveBroadcastHandlersIf", (), {"methods": None}),
    ("AddPythonFuncHandlerForInstance", (1,), {}),
    ("AddPythonFuncHandlerForInstance", (), {}),
    ("AddPythonFuncHandlerForInstance", (1, "m.f", 3), {}),
    ("AddPythonFuncHandlerForInstance", (1,), {"qualified_name": "m.f"}),
    ("AddPythonFuncHandlerForInstance", (1, "m.f"), {"event_type": 2}),
    ("RemoveHandlerForInstance", (), {"qualified_name": "m.f"}),
    ("RemoveHandlerForInstance", (1, "m.f"), {"self": None}),
    ("AddOldestPythonFuncHandlerForInstance", (1,), {}),
    ("AddOldestPythonFuncHandlerForInstance", (1, "m.f"), {"name": "x"}),
    ("AddPythonMethodHandlerForInstance", (1,), {}),
    ("AddPythonMethodHandlerForInstance", (), {"method_name": "m",
                                               "event_type": 1}),
]


@pytest.mark.parametrize("name, args, kwargs", _BIND_CALLS,
                         ids=["%s-%d" % (c[0], i)
                              for i, c in enumerate(_BIND_CALLS)])
def test_c_argument_binding_reads_as_cpython(name, args, kwargs):
    """The C methods bind their arguments as the Python defs did: the same
    TypeError text (qualified name, counts with self, CPython's check
    order) or, when the call binds, success (Task 4 review Minor 1)."""
    from engine.appc import events
    owner = getattr(events, _SIGNATURE_OWNER[name])
    outcomes = []
    for fn in (getattr(_Signatures(), name), getattr(owner(), name)):
        try:
            fn(*args, **kwargs)
            outcomes.append("ok")
        except TypeError as e:
            outcomes.append(str(e))
    assert outcomes[1] == outcomes[0]


def test_getattr_suppresses_only_attribute_error():
    trace = diff.run_case("getattr_only_attribute_error", "oracle")
    assert ("result", "AddEvent:attr", "ok", None) in trace
    assert ("result", "AddEvent:key", "raise", "KeyError", "'key_prop'") in trace
    assert ("result", "ProcessEvent:key", "raise", "KeyError",
            "'key_prop'") in trace


def test_outside_drop_mid_dispatch_respects_the_snapshots():
    trace = diff.run_case("outside_drop_mid_dispatch", "oracle")
    # Dropped by f0: f1 still runs (func snapshot), m1 does not (the method
    # list is snapshotted after the func walk).
    assert _calls_of(trace, "AddEvent") == ["_fz_bus_h.f0", "_fz_bus_h.f1",
                                            "Owner.m0"]
    # Dropped by m2 inside the method walk: m3 still runs.
    assert _calls_of(trace, "AddEvent:method-walk") == ["Owner.m2", "Owner.m3"]


def test_dead_filter_left_out_of_a_rebuilt_index():
    trace = diff.run_case("handler_key_dead_filter_reindex", "oracle")
    final = trace[-1]
    method = dict(final[1]["method"])
    # The unfiltered (W0, m0) was appended once (the second deduped); the
    # dead-filtered entry was pruned by the post.
    assert [(e[0], e[1], e[2]) for e in method[1001]["entries"]] == [
        ("W0", "m0", None)]
    assert _calls(trace) == ["Owner.m0"]


@pytest.mark.parametrize("impl", ["oracle", "live"])
def test_wrapper_overrides_are_not_called(impl):
    """A TGPythonInstanceWrapper subclass's GetPyWrapper / _owner_gone are
    never called by the bus: the stock bodies run (T20 slice 20-L, Ruling
    T20-25 L-3 (a)). W5's events go to the owner it was given, P3, never
    to its override's PA -- through the broadcast and through its own
    ProcessEvent."""
    trace = diff.run_case("wrapper_overrides", impl)
    assert not [r for r in trace if r[0] in ("GetPyWrapper", "_owner_gone")]
    calls = [r[:3] for r in trace if r[0] == "call"]
    assert ("call", "Owner.m0", "P3") in calls
    assert ("call", "Owner.m3", "P3") in calls
    assert not [c for c in calls if c[2] == "PA"]


@pytest.mark.parametrize("impl", ["oracle", "live"])
def test_event_getter_overrides_are_not_called(impl):
    """A TGEvent subclass's Python GetDestination / GetEventType are never
    called by the bus: it reads TGEvent's C getters (T20 slice 20-L, Ruling
    T20-25 L-3 (a)); the handlers still run as for a plain event. The only
    reads left are a Python caller's: the broadcast-failure log
    (TGEventManager._log_broadcast_failure, Python) reads the type right
    after the handler that raised."""
    trace = diff.run_case("spy_reads", impl)
    spies = [i for i, r in enumerate(trace) if r[0] == "spy"]
    assert len(spies) == 2, spies              # one failure per bus call
    for i in spies:
        assert trace[i][1] == "gt" and trace[i - 1][0] == "raise", trace[i - 1:i + 1]
    calls = [r[1] for r in trace if r[0] == "call"]
    assert calls.count("_fz_bus_h.f2") == 2 and calls.count("Owner.m0") == 2


@pytest.mark.parametrize("impl", ["oracle", "live"])
def test_a_duck_event_is_dispatched_by_its_own_getters(impl):
    """A duck event (no App class on its MRO; fix round 1, Ruling T20-33,
    Y I-1): the bus asks its own GetEventType and GetDestination by
    attribute -- dispatched under 1001 (its getter), not 1002 (its
    `_event_type`), routed by X1 (its getter), not X0 (its `_destination`)."""
    trace = diff.run_case("duck_event_routes", impl)
    reads = {r[1] for r in trace if r[0] == "duck"}
    assert reads == {"gt", "gd"}
    assert _calls(trace) == ["_fz_bus_h.f0", "_fz_bus_h.f1", "Owner.m0"]


@pytest.mark.parametrize("impl", ["oracle", "live"])
def test_instance_attribute_getters_are_not_asked(impl):
    """A TGEvent's instance-level GetEventType / GetDestination (fix round 1,
    X Minor 2): never asked; the event goes by `_event_type` 1001 and
    `_destination` X0."""
    trace = diff.run_case("instance_attribute_getters_ignored", impl)
    assert not [r for r in trace if r[0] == "instance"]
    assert _calls(trace) == ["_fz_bus_h.f0"]


@pytest.mark.parametrize("impl", ["oracle", "live"])
def test_patches_of_the_app_classes_own_methods_are_not_called(impl):
    """Patches of TGEvent.GetEventType / GetDestination and of
    TGPythonInstanceWrapper.GetPyWrapper / _owner_gone themselves (fix round
    1, Ruling T20-33, Y I-2): never called by the bus. The events go by type
    1001 and destination X0 (not 1002 / X1), W0's events reach its owner P0
    (not PA2), and no entry is pruned as dead."""
    trace = diff.run_case("app_class_patches_ignored", impl)
    assert not [r for r in trace if r[0] == "patched"]
    calls = [r[:3] for r in trace if r[0] == "call"]
    assert [c[1] for c in calls] == [
        "_fz_bus_h.f0", "Owner.m0", "Owner.m1", "Owner.m2",
        "_fz_bus_h.f0", "Owner.m0", "Owner.m1"]
    assert {c[2] for c in calls if c[1] in ("Owner.m0", "Owner.m2")} == {"P0"}
    states = [dict(r[1]["method"]) for r in trace if r[0] == "state"]
    assert [(e[0], e[1]) for e in states[-1][1001]["entries"]] == [
        ("W0", "m0"), ("W1", "m1"), ("W4", "m3")]


@pytest.mark.parametrize("impl", ["oracle", "live"])
def test_the_method_walks_prunes_read_a_spy_events_type_natively(impl):
    """The walk's two prunes (a dead filter, an owner gone mid-walk) on a
    spy event (fix round 1, Y M-3): both prune, and the spy's getters are
    never asked."""
    trace = diff.run_case("spy_event_prunes_dead_entries", impl)
    assert not [r for r in trace if r[0] == "spy"]
    states = [dict(r[1]["method"]) for r in trace if r[0] == "state"]
    assert [[(e[0], e[1]) for e in s[1001]["entries"]] for s in states] == [
        [("W3", "m1")], [("W3", "m1")]]
    assert _calls(trace) == ["Owner.m1", "Owner.m1"]


def test_normal_post_releases_the_event_and_validation_is_compared():
    trace = diff.run_case("non_int_stub_key", "oracle")
    states = [r for r in trace if r[0] == "state"]
    assert all(s[5] is True for s in states)        # released by AddEvent
    warned, undefined, hits = states[0][6]
    assert warned == ["ET_FZ_STUB"]
    assert undefined[0][0] == "ET_FZ_STUB" and \
        "AddBroadcastPythonFuncHandler(_fz_bus_h.f0)" in undefined[0][1]
    assert hits and hits[0][0] == ("EventType", "ET_FZ_STUB")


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
    import copy
    import gc
    import sys
    from engine.appc import events
    from engine.core import stub_telemetry
    limit, gc_on, err = sys.getrecursionlimit(), gc.isenabled(), sys.stderr
    tables = diff.table_objects()
    undefined = copy.deepcopy(events._undefined_event_types)
    warned = set(events._warned_event_types)
    telemetry = (stub_telemetry.ENABLED, dict(stub_telemetry._attr_hits))
    diff.run(_SEED0, "live")
    diff.run_case("rf5_deep_call_next_chain", "oracle")
    diff.run_case("non_int_stub_key", "live")
    assert sys.getrecursionlimit() == limit
    assert gc.isenabled() == gc_on
    assert sys.stderr is err
    assert diff._W is None
    assert all(a is b for a, b in zip(diff.table_objects(), tables))
    assert events._freed_types == {} and events._freed_carry == {}
    assert events._undefined_event_types == undefined
    assert events._warned_event_types == warned
    assert (stub_telemetry.ENABLED, dict(stub_telemetry._attr_hits)) == telemetry
    assert diff.MOD1 not in sys.modules and diff.MOD2 not in sys.modules
    assert events._SWEEP_SMALL == 64 and events._PRUNE_FLOOR == 32


def test_the_recorded_cases_are_the_cases_run():
    """The vector file holds exactly the cases this file replays: every
    seed of ebv.SEEDS, every named case, the depths (a case recorded and
    never replayed, or replayed and never recorded, fails here)."""
    doc = cv.load_cases(ebv.EVENT_BUS)
    assert doc["format"] == ebv.FMT
    assert set(doc["cases"]) == ebv.case_names()
