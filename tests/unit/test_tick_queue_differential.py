"""The tick-queue differential (native App layer Stage 8d, Task 1).

`tests/helpers/tick_queue_oracle.py` is today's three per-tick deferred
lists, frozen (alert levels, group changes, condition events: spec §2.5
Q1-Q5); `tests/helpers/tick_queue_diff.py` drives seeded op streams through
it and through the live engine and returns comparable traces. Here the
oracle is compared with ``live``: since Stage 8d.2 the native ``TickQueues``
(native/src/host/tick_queues.cc), and this file stays the authority (spec
§4).

Seed count: ``DAUNTLESS_TICK_QUEUE_SEEDS`` (default 1000), first seed
``DAUNTLESS_TICK_QUEUE_SEED0`` (default 0), 200 ops each.
"""
from __future__ import annotations

import ast
import inspect
import os
import textwrap

import pytest

from tests.helpers import tick_queue_diff as diff
from tests.helpers import tick_queue_oracle as oracle

_SEEDS = int(os.environ.get("DAUNTLESS_TICK_QUEUE_SEEDS", "1000"))
_SEED0 = int(os.environ.get("DAUNTLESS_TICK_QUEUE_SEED0", "0"))


@pytest.fixture
def impls(monkeypatch):
    live = diff.LiveImpl(monkeypatch)
    orc = diff.OracleImpl(live.et_group_changed, live.cond_types)
    yield live, orc
    live.clear_all()
    orc.clear_all()


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


# -- the oracle is today's Python, verbatim --------------------------------

def test_oracle_bodies_match_the_python_still_in_the_engine():
    """Every oracle body whose live body is still Python is statement-for-
    statement the same (AST, docstring and imports aside). A body an 8d
    task deletes goes in oracle.PORTED, never edited here."""
    checked, mismatched = diff.compare_with_live()
    assert not mismatched, mismatched
    assert checked == 7 - len(oracle.PORTED)


def test_oracle_imports_no_engine_code():
    tree = ast.parse(inspect.getsource(oracle))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    assert not [n for n in names if n.split(".")[0] in ("engine", "App")], names


def _calls_in(fn):
    """The dotted names of every call in `fn`'s body, in source order."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            parts = []
            while isinstance(f, ast.Attribute):
                parts.append(f.attr)
                f = f.value
            if isinstance(f, ast.Name):
                parts.append(f.id)
            out.append((node.lineno, node.col_offset, ".".join(reversed(parts))))
    return [name for _, _, name in sorted(out)]


_DRAINS = ("apply_pending_alert_levels", "ObjectGroup.deliver_changes",
           "deliver_condition_events")


def test_gameloop_tick_drains_alerts_then_groups_then_conditions():
    """The oracle's drain_tick is GameLoop's three drains, in that order
    (Q4). Since Stage 8d.2 the live GameLoop.tick and LiveImpl.tick make
    the one native call that runs them (``_h.tickq_drain``), so the order
    inside it is the seeded differential's to prove (LiveImpl.tick IS that
    call); this pins that both call it, once, and nothing older."""
    from engine.core.loop import GameLoop
    drains = [c for c in _calls_in(oracle.drain_tick) if c in _DRAINS]
    assert drains == list(_DRAINS), drains
    for fn in (GameLoop.tick, diff.LiveImpl.tick):
        calls = _calls_in(fn)
        assert [c for c in calls if c.endswith("tickq_drain")] == [
            "_h.tickq_drain"], (fn, calls)
        assert not [c for c in calls
                    if c.split(".")[-1] in ("apply_pending_alert_levels",
                                            "deliver_changes",
                                            "deliver_condition_events",
                                            "tickq_drain_conditions")], (
            fn, calls)


# -- live == oracle --------------------------------------------------------

def test_seeded_streams_live_equals_oracle(impls):
    live, orc = impls
    seen = set()
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        ops = diff.gen_ops(seed)
        a = diff.run(ops, orc)
        b = diff.run(ops, live)
        _assert_same(a, b, "seed %d (oracle vs live)" % seed)
        seen |= diff.coverage(ops, a)
    if _SEEDS >= 200:
        missing = sorted(_REQUIRED - seen)
        assert not missing, missing


#: What the seeds must reach between them (spec §4 8d's op list).
_REQUIRED = {
    "alert handler posts alert", "alert handler posts group",
    "alert handler posts cond", "group handler posts alert",
    "group handler posts group", "group handler posts cond",
    "cond handler posts alert", "cond handler posts group",
    "cond handler posts cond",
    "alert handler runs boundary", "group handler runs boundary",
    "cond handler runs boundary",
    "alert handler's QueueRaise propagated out of tick",
    "alert handler's QueueAbort propagated out of tick",
    "group handler's QueueRaise logged",
    "group handler's QueueAbort propagated out of tick",
    "cond handler's QueueRaise logged",
    "cond handler's QueueAbort propagated out of tick",
    "cond handler's QueueAbort propagated out of boundary",
    "duplicate group mark", "duplicate condition post",
    "swap_sdk with something queued", "swap_mission with something queued",
    "boundary with alerts and conditions queued",
    # Review fixes: I1 lifetime, I2 swaps mid-drain, M1 scoped boundary,
    # L3 AddEvent replaced mid-drain.
    "fresh alert alive while queued", "fresh group alive while queued",
    "fresh cond alive while queued",
    "fresh alert freed by tick", "fresh group freed by tick",
    "fresh cond freed by tick", "fresh cond freed by boundary",
    "fresh alert freed by swap_sdk", "fresh group freed by swap_mission",
    "fresh cond freed by swap_mission",
    "fresh alert freed by a raising tick",
    "fresh group freed by a raising tick",
    "alert handler freshs alert", "group handler freshs group",
    "cond handler freshs cond",
    "alert handler runs swap_sdk", "alert handler runs swap_mission",
    "group handler runs swap_sdk", "group handler runs swap_mission",
    "cond handler runs swap_sdk", "cond handler runs swap_mission",
    "scoped_boundary with conditions queued",
    "alert handler runs scoped_boundary", "group handler runs scoped_boundary",
    "cond handler runs scoped_boundary",
    "group handler runs swap_add_event", "cond handler runs swap_add_event",
    "group delivered through a swapped AddEvent",
    "cond delivered through a swapped AddEvent",
}


# -- named cases: each rule on its own, both sides -------------------------

_CASES = {
    # Q1: a level queued by SetAlertLevel waits for the next tick.
    "alert_posted_in_handler_waits": [
        ("arm", "S0", (("post", "alert", "S1", 2),)),
        ("post", "alert", "S0", 1), ("tick",), ("tick",)],
    # Q1: no try; the rest of the copied batch is lost.
    "alert_raise_loses_the_batch": [
        ("arm", "S0", (("raise", "exc", 1),)),
        ("post", "alert", "S0", 1), ("post", "alert", "S1", 1),
        ("post", "group", "G0"), ("tick",), ("tick",)],
    # Q2: one event per group, first-mark order; a handler's marks wait.
    "group_dedupe_and_swap": [
        ("post", "group", "G1"), ("post", "group", "G0"),
        ("post", "group", "G1"),
        ("arm", "G1", (("post", "group", "G1"), ("post", "group", "G2"))),
        ("tick",), ("tick",)],
    # Q2: Exception logged, the next group still posts; BaseException
    # propagates and the rest of the swapped batch is lost.
    "group_raises": [
        ("arm", "G0", (("raise", "exc", 1),)),
        ("arm", "G1", (("raise", "base", 2),)),
        ("post", "group", "G0"), ("post", "group", "G1"),
        ("post", "group", "G2"), ("post", "cond", "C0"), ("tick",),
        ("tick",)],
    # Q3: an event queued by a condition handler goes out in the same
    # drain (to empty), unlike Q1's and Q2's.
    "cond_posted_in_handler_same_drain": [
        ("arm", "E0", (("post", "cond", "C1"),)),
        ("post", "cond", "C0"), ("tick",)],
    # Q3: drained to empty, no dedupe; Exception logged; BaseException
    # propagates and the rest STAY queued.
    "cond_drain_to_empty_and_raises": [
        ("arm", "E0", (("post", "cond", "C1"),)),
        ("arm", "E1", (("raise", "exc", 1),)),
        ("arm", "E2", (("raise", "base", 2),)),
        ("post", "cond", "C0"), ("post", "cond", "C0"),
        ("post", "cond", "C2"), ("post", "cond", "C1"),
        ("post", "cond", "C3"), ("tick",), ("tick",)],
    # Q4: the boundary drains the conditions alone, also from a handler.
    "boundary_drains_conditions_only": [
        ("post", "alert", "S0", 2), ("post", "group", "G0"),
        ("post", "cond", "C0"), ("boundary",),
        ("arm", "G0", (("post", "cond", "C1"), ("boundary",),
                       ("post", "cond", "C2"))),
        ("tick",), ("tick",)],
    # I1: a queued object is held by the queue alone, and freed by the
    # drain, the swap or the raise that drops it (run with collect=True).
    "lifetime_drains": [
        ("fresh", "alert", 1), ("fresh", "group"), ("fresh", "cond"),
        ("tick",), ("fresh", "cond"), ("boundary",)],
    "lifetime_swaps": [
        ("fresh", "alert", 2), ("fresh", "group"), ("fresh", "cond"),
        ("swap_mission",), ("swap_sdk",)],
    "lifetime_raised_drains": [
        ("arm", "S0", (("raise", "exc", 1),)),
        ("post", "alert", "S0", 1), ("fresh", "alert", 2),
        ("fresh", "group"), ("tick",),
        ("arm", "G0", (("raise", "base", 2),)),
        ("post", "group", "G0"), ("fresh", "group"), ("fresh", "cond"),
        ("tick",),
        ("arm", "E0", (("raise", "base", 3),)),
        ("post", "cond", "C0"), ("fresh", "cond"), ("tick",), ("tick",)],
    # I2: a mission swap from inside each kind's handler, mid-drain: the
    # alert and group batches are locals and run on; the condition drain
    # pops the live list and stops.
    "swap_in_alert_handler": [
        ("arm", "S0", (("swap_sdk",), ("post", "alert", "S2", 0),
                       ("swap_mission",))),
        ("post", "alert", "S0", 1), ("post", "alert", "S1", 2),
        ("post", "group", "G0"), ("post", "cond", "C0"), ("tick",),
        ("tick",)],
    "swap_in_group_handler": [
        ("arm", "G0", (("swap_mission",), ("post", "group", "G2"),
                       ("swap_sdk",))),
        ("post", "alert", "S0", 1), ("post", "group", "G0"),
        ("post", "group", "G1"), ("post", "cond", "C0"), ("tick",),
        ("tick",)],
    "swap_in_cond_handler": [
        ("arm", "E0", (("swap_mission",), ("post", "cond", "C2"))),
        ("post", "cond", "C0"), ("post", "cond", "C1"), ("tick",),
        ("tick",)],
    # M1: a boundary while deferring (inside effect_queue.scope()) drains
    # nothing, at the top level and from a handler.
    "scoped_boundary_defers": [
        ("post", "cond", "C0"), ("scoped_boundary",), ("boundary",),
        ("arm", "G0", (("post", "cond", "C1"), ("scoped_boundary",),
                       ("post", "cond", "C2"))),
        ("post", "group", "G0"), ("tick",)],
    # L3: AddEvent replaced mid-drain is looked up again per event; and the
    # whole event identity (type, destination, source, payload) arrives.
    "add_event_replaced_mid_drain": [
        ("arm", "G0", (("swap_add_event",),)),
        ("arm", "E0", (("swap_add_event",),)),
        ("post", "group", "G0"), ("post", "group", "G1"),
        ("post", "cond", "C0"), ("post", "cond", "C1"),
        ("post", "cond", "C2"), ("tick",)],
    # Q5: the two reset sites clear their own lists.
    "swaps": [
        ("post", "alert", "S0", 2), ("post", "group", "G0"),
        ("post", "cond", "C0"), ("swap_mission",), ("swap_sdk",),
        ("post", "alert", "S1", 0), ("post", "group", "G1"),
        ("post", "cond", "C1"), ("swap_sdk",), ("swap_mission",),
        ("tick",)],
}


@pytest.mark.parametrize("name", sorted(_CASES))
def test_named_case_live_equals_oracle(impls, name):
    live, orc = impls
    ops = _CASES[name]
    collect = name.startswith("lifetime_")
    a = diff.run(ops, orc, collect=collect)
    b = diff.run(ops, live, collect=collect)
    _assert_same(a, b, name)


def test_named_cases_pin_the_rules(impls):
    """The oracle's own answers to the named cases, spelt out, so the rules
    are readable here and a mis-copied oracle cannot agree with a broken
    live side."""
    live, orc = impls
    et_g = live.et_group_changed

    def rows(t, *kinds):
        return [r for r in t if r[0] in kinds]

    def queues(t):
        return [r[1:] for r in t if r[0] == "queues"]

    # Q1: S1's level, queued by S0's SetAlertLevel, applies a tick later.
    t = diff.run(_CASES["alert_posted_in_handler_waits"], orc)
    assert rows(t, "alert") == [("alert", "S0", 1, "S0"),
                                ("alert", "S1", 2, "S1")]
    assert queues(t)[2:] == [((("S1", 2),), (), ()), ((), (), ())]

    # Q1: the raise ends the tick; S1's level is lost, groups not drained.
    t = diff.run(_CASES["alert_raise_loses_the_batch"], orc)
    assert rows(t, "alert", "group", "raised") == [
        ("alert", "S0", 1, "S0"),
        ("raised", "tick", "QueueRaise", "planted 1"),
        ("group", "G0", et_g, "G0", None, None, "A")]
    assert queues(t)[4] == ((), ("G0",), ())

    # Q2: one event per group in first-mark order; G1's own marks wait.
    t = diff.run(_CASES["group_dedupe_and_swap"], orc)
    assert [r[1] for r in rows(t, "group")] == ["G1", "G0", "G1", "G2"]
    assert queues(t)[4] == ((), ("G1", "G2"), ())

    # Q2: Exception logged and G1 still posts; G1's BaseException ends the
    # tick, G2 is lost, the conditions wait for the next tick.
    t = diff.run(_CASES["group_raises"], orc)
    assert rows(t, "group", "group_fail", "raised", "cond") == [
        ("group", "G0", et_g, "G0", None, None, "A"),
        ("group_fail", "ObjectGroup changed -> ObjectGroup", et_g, "G0"),
        ("group", "G1", et_g, "G1", None, None, "A"),
        ("raised", "tick", "QueueAbort", "planted 2"),
        ("cond", "E0", live.cond_types[0], None, None, None, "A")]
    assert queues(t)[6] == ((), (), ("E0",))

    # Q3: E1, queued by E0's handler, is delivered by the same tick.
    t = diff.run(_CASES["cond_posted_in_handler_same_drain"], orc)
    assert [r[1] for r in rows(t, "cond")] == ["E0", "E1"]
    assert queues(t)[2] == ((), (), ())

    # Q3: drained to empty (E0's handler queues E1 behind), no dedupe (E0
    # twice), C3 posts nothing; E2's BaseException leaves the rest queued;
    # E1's Exception is logged.
    t = diff.run(_CASES["cond_drain_to_empty_and_raises"], orc)
    assert [r[1] for r in rows(t, "cond")] == ["E0", "E0", "E2", "E1", "E1"]
    assert queues(t)[7] == ((), (), ("E0", "E0", "E2", "E1"))
    assert queues(t)[8] == ((), (), ("E1", "E1"))
    assert ("cond_fail", "AI add activation event", "QueueRaise",
            "planted 1") in t

    # Q4: the boundary drains only the conditions; from inside a group
    # handler it delivers E1 before the tick's own condition drain.
    t = diff.run(_CASES["boundary_drains_conditions_only"], orc)
    assert queues(t)[3] == ((("S0", 2),), ("G0",), ())
    assert [r[:2] for r in rows(t, "alert", "group", "cond")] == [
        ("cond", "E0"), ("alert", "S0"), ("group", "G0"), ("cond", "E1"),
        ("cond", "E2")]

    # Q5: reset_mission_state clears groups and conditions, reset_sdk_
    # globals the alerts, and neither the other's.
    t = diff.run(_CASES["swaps"], orc)
    q = queues(t)
    assert q[3] == ((("S0", 2),), (), ())
    assert q[4] == ((), (), ())
    assert q[8] == ((), ("G1",), ("E1",))
    assert q[9] == ((), (), ())

    def alive(t):
        return [r[1] for r in t if r[0] == "alive"]

    # I1: alive exactly while queued; the tick, the boundary and the swaps
    # free what they drop.
    t = diff.run(_CASES["lifetime_drains"], orc, collect=True)
    assert alive(t) == [("F0.alert",), ("F0.alert", "F1.group"),
                        ("F0.alert", "F1.group", "F2.cond"), (),
                        ("F3.cond",), ()]
    t = diff.run(_CASES["lifetime_swaps"], orc, collect=True)
    assert alive(t)[3:] == [("F0.alert",), ()]
    # A raising alert drain drops its batch (F0 freed) but the groups wait
    # (F1 alive); a raising group drain drops its batch (F2, and F1 with
    # it) while the conditions wait (F3); a raising condition drain leaves
    # the rest queued (F4 alive until the next tick).
    t = diff.run(_CASES["lifetime_raised_drains"], orc, collect=True)
    a = alive(t)
    assert a[4] == ("F1.group",)
    assert a[9] == ("F3.cond",)
    assert a[13] == ("F4.cond",)
    assert a[14] == ()
    assert t[-1] == ("alive_end", ())

    # I2: alerts and groups run their batch on past a mid-drain swap (what
    # the handler posts after it waits for the next tick); the condition
    # drain stops at the swap.
    t = diff.run(_CASES["swap_in_alert_handler"], orc)
    assert [r[:2] for r in rows(t, "alert", "group", "cond")] == [
        ("alert", "S0"), ("alert", "S1"), ("alert", "S2")]
    t = diff.run(_CASES["swap_in_group_handler"], orc)
    assert [r[:2] for r in rows(t, "alert", "group", "cond")] == [
        ("alert", "S0"), ("group", "G0"), ("group", "G1"), ("group", "G2")]
    t = diff.run(_CASES["swap_in_cond_handler"], orc)
    assert [r[1] for r in rows(t, "cond")] == ["E0", "E2"]

    # M1: inside the scope the boundary drains nothing, nor does the scope
    # exit; the plain boundary does.
    t = diff.run(_CASES["scoped_boundary_defers"], orc)
    assert queues(t)[1] == ((), (), ("E0",))
    assert queues(t)[2] == ((), (), ())
    assert [r[1] for r in rows(t, "cond")] == ["E0", "E1", "E2"]
    assert rows(t, "cond")[1:] == [r for r in rows(t, "cond")
                                   if r[1] in ("E1", "E2")]

    # L3: the event after the replacement goes through the new AddEvent,
    # and each event arrives whole.
    t = diff.run(_CASES["add_event_replaced_mid_drain"], orc)
    ct = live.cond_types
    assert rows(t, "group", "cond") == [
        ("group", "G0", et_g, "G0", None, None, "A"),
        ("group", "G1", et_g, "G1", None, None, "B"),
        ("cond", "E0", ct[0], None, None, None, "B"),
        ("cond", "E1", ct[1], "S1", "G1", 7, "A"),
        ("cond", "E2", ct[2], None, "S2", "e2", "A")]


# -- where GameLoop drains, and the third clear site (review I3, L2) -------

def _top_level_index(body, pred):
    """Indices of the top-level statements of `body` containing a node
    for which pred(node) is true."""
    return [i for i, stmt in enumerate(body)
            if any(pred(n) for n in ast.walk(stmt))]


def _is_call_to(name):
    def pred(node):
        if not isinstance(node, ast.Call):
            return False
        f = node.func
        last = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        return last == name
    return pred


def test_gameloop_tick_drains_after_the_ai_window_before_the_crew():
    """The drain (``_h.tickq_drain``, alerts then groups then conditions
    inside it) is a bare top-level statement of GameLoop.tick (so
    unconditional), called once in the whole body, after the statement
    that runs tick_all_ai and before the character pump and the proximity
    pass."""
    from engine.core.loop import GameLoop
    fn = ast.parse(textwrap.dedent(inspect.getsource(GameLoop.tick))).body[0]
    body = fn.body
    ai = _top_level_index(body, _is_call_to("tick_all_ai"))
    chars = _top_level_index(body, _is_call_to("_pump_bridge_character_queues"))
    prox = _top_level_index(body, _is_call_to("evaluate_proximity_checks"))
    assert len(ai) == 1 and len(chars) == 1 and len(prox) == 1, (ai, chars,
                                                                  prox)
    calls = [n for n in ast.walk(fn) if _is_call_to("tickq_drain")(n)]
    assert len(calls) == 1, len(calls)
    at = [i for i, stmt in enumerate(body)
          if isinstance(stmt, ast.Expr) and stmt.value is calls[0]]
    assert len(at) == 1, "tickq_drain is not a bare top-level call"
    assert ai[0] < at[0] < chars[0] < prox[0], (ai, at, chars, prox)


def test_conftest_per_test_reset_clears_the_alerts():
    """tests/conftest.py's autouse reset is a third alert-clear site
    (oracle.clear_at_conftest_reset): since Stage 8d.2 the native queue's
    ``tickq_clear("alerts")``, once, and outside any ``try`` (one would
    hide a missing binding)."""
    import tests.conftest as conftest
    fn = ast.parse(textwrap.dedent(inspect.getsource(
        conftest._reset_leakable_engine_globals_body))).body[0]
    clears = [n for n in ast.walk(fn)
              if _is_call_to("tickq_clear")(n)]
    assert len(clears) == 1, len(clears)
    assert [a.value for a in clears[0].args] == ["alerts"]
    assert not [t for t in ast.walk(fn) if isinstance(t, ast.Try)
                and any(n is clears[0] for n in ast.walk(t))]
