"""The tick-queue differential (native App layer Stage 8d, Tasks 1 and 8.end).

`tests/helpers/tick_queue_diff.py` drives seeded op streams and the named
cases below through the live engine (the native ``TickQueues``,
native/src/host/tick_queues.cc, since Stage 8d.2) and returns comparable
traces. The frozen Python oracle of the three per-tick deferred lists (alert
levels, group changes, condition events: spec §2.5 Q1-Q5) retired at Stage
8.end: its traces are the recorded vectors, which
tests/unit/test_tick_queue_vectors.py replays (spec §4). What stays here:
the rules spelt out on the named cases (each the oracle's own answer), the
seeded streams' coverage, and where GameLoop drains.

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

_SEEDS = int(os.environ.get("DAUNTLESS_TICK_QUEUE_SEEDS", "1000"))
_SEED0 = int(os.environ.get("DAUNTLESS_TICK_QUEUE_SEED0", "0"))


@pytest.fixture
def live(monkeypatch):
    impl = diff.LiveImpl(monkeypatch)
    yield impl
    impl.clear_all()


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


def test_gameloop_tick_drains_alerts_then_groups_then_conditions():
    """GameLoop's three drains run alerts, then groups, then conditions
    (Q4). Since Stage 8d.2 the live GameLoop.tick and LiveImpl.tick make
    the one native call that runs them (``_h.tickq_drain``), so the order
    inside it is the recorded vectors' and the named rules' to prove
    (LiveImpl.tick IS that call); this pins that both call it, once, and
    nothing older."""
    from engine.core.loop import GameLoop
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


# -- the seeded streams' coverage -----------------------------------------

def test_seeded_streams_cover_the_rules(live):
    seen = set()
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        ops = diff.gen_ops(seed)
        seen |= diff.coverage(ops, diff.run(ops, live))
    if _SEEDS >= 200:
        missing = sorted(_REQUIRED - seen)
        assert not missing, missing


#: What the seeds must reach between them (spec §4 8d's op list). No
#: "alert handler ..." entry since Ruling OVR-1: the alert drain applies each
#: level through ShipClass's C SetAlertLevel and runs no Python, so a
#: reaction armed on a ship never runs (the named cases below pin that, and
#: test_the_alert_drain_* pin its two rules on their own).
_REQUIRED = {
    "group handler posts alert",
    "group handler posts group", "group handler posts cond",
    "cond handler posts alert", "cond handler posts group",
    "cond handler posts cond",
    "group handler runs boundary", "cond handler runs boundary",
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
    "group handler freshs group", "cond handler freshs cond",
    "group handler runs swap_sdk", "group handler runs swap_mission",
    "cond handler runs swap_sdk", "cond handler runs swap_mission",
    "scoped_boundary with conditions queued",
    "group handler runs scoped_boundary", "cond handler runs scoped_boundary",
    "group handler runs swap_add_event", "cond handler runs swap_add_event",
    "group delivered through a swapped AddEvent",
    "cond delivered through a swapped AddEvent",
}


# -- named cases: each rule on its own ------------------------------------

_CASES = {
    # Q1 (Ruling OVR-1): the drain applies the level through ShipClass's C
    # SetAlertLevel; the ships' override, and a reaction armed on it, never
    # run (before: S0's handler queued S1's level for the next tick).
    "alert_drain_runs_no_python": [
        ("arm", "S0", (("post", "alert", "S1", 2),)),
        ("post", "alert", "S0", 1), ("tick",), ("tick",)],
    # Q1 (Ruling OVR-1): a raise armed on a ship never fires; the whole
    # batch is applied and the groups drain in the same tick (before: the
    # raise ended the tick and S1's level was lost; a raise from the C
    # SetAlertLevel itself still does: test_the_alert_drain_raise_loses_
    # the_rest_of_the_batch).
    "alert_arm_never_runs": [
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
    # group batch is a local and runs on; the condition drain pops the live
    # list and stops. A ship's armed swap never runs (Ruling OVR-1: the
    # alert drain runs no Python).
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


def test_named_cases_pin_the_rules(live):
    """The retired oracle's own answers to the named cases, spelt out (they
    held for it and for the live side until 8.end), so the rules are
    readable here and pin the live side now the oracle is gone."""
    et_g = live.et_group_changed

    def rows(t, *kinds):
        return [r for r in t if r[0] in kinds]

    def queues(t):
        return [r[1:] for r in t if r[0] == "queues"]

    # Q1 (Ruling OVR-1): S0's level is applied by the C SetAlertLevel; the
    # override is never called, so the reaction armed on S0 never runs and
    # S1's level is never queued. A Python caller still reaches the
    # override.
    t = diff.run(_CASES["alert_drain_runs_no_python"], live)
    assert rows(t, "alert_applied", "alert_override_called", "react") == [
        ("alert_applied", "S0", 1, 1)]
    assert queues(t)[2:] == [((), (), ()), ((), (), ())]
    live.world = diff.World(live)
    live.ships["S2"].SetAlertLevel(2)
    assert live.world.trace == [("alert_override_called", "S2", 2)]
    live.world = None

    # Q1 (Ruling OVR-1): the raise armed on S0 never fires; both levels and
    # the group go out in the first tick.
    t = diff.run(_CASES["alert_arm_never_runs"], live)
    assert rows(t, "alert_applied", "group", "raised", "react") == [
        ("group", "G0", et_g, "G0", None, None, "A"),
        ("alert_applied", "S0", 1, 1), ("alert_applied", "S1", 1, 1)]
    assert queues(t)[4] == ((), (), ())

    # Q2: one event per group in first-mark order; G1's own marks wait.
    t = diff.run(_CASES["group_dedupe_and_swap"], live)
    assert [r[1] for r in rows(t, "group")] == ["G1", "G0", "G1", "G2"]
    assert queues(t)[4] == ((), ("G1", "G2"), ())

    # Q2: Exception logged and G1 still posts; G1's BaseException ends the
    # tick, G2 is lost, the conditions wait for the next tick.
    t = diff.run(_CASES["group_raises"], live)
    assert rows(t, "group", "group_fail", "raised", "cond") == [
        ("group", "G0", et_g, "G0", None, None, "A"),
        ("group_fail", "ObjectGroup changed -> ObjectGroup", et_g, "G0"),
        ("group", "G1", et_g, "G1", None, None, "A"),
        ("raised", "tick", "QueueAbort", "planted 2"),
        ("cond", "E0", live.cond_types[0], None, None, None, "A")]
    assert queues(t)[6] == ((), (), ("E0",))

    # Q3: E1, queued by E0's handler, is delivered by the same tick.
    t = diff.run(_CASES["cond_posted_in_handler_same_drain"], live)
    assert [r[1] for r in rows(t, "cond")] == ["E0", "E1"]
    assert queues(t)[2] == ((), (), ())

    # Q3: drained to empty (E0's handler queues E1 behind), no dedupe (E0
    # twice), C3 posts nothing; E2's BaseException leaves the rest queued;
    # E1's Exception is logged.
    t = diff.run(_CASES["cond_drain_to_empty_and_raises"], live)
    assert [r[1] for r in rows(t, "cond")] == ["E0", "E0", "E2", "E1", "E1"]
    assert queues(t)[7] == ((), (), ("E0", "E0", "E2", "E1"))
    assert queues(t)[8] == ((), (), ("E1", "E1"))
    assert ("cond_fail", "AI add activation event", "QueueRaise",
            "planted 1") in t

    # Q4: the boundary drains only the conditions; from inside a group
    # handler it delivers E1 before the tick's own condition drain. (The
    # alert level is traced when the tick returns: alerts-before-groups is
    # test_the_alert_drain_runs_before_the_groups'.)
    t = diff.run(_CASES["boundary_drains_conditions_only"], live)
    assert queues(t)[3] == ((("S0", 2),), ("G0",), ())
    assert [r[:2] for r in rows(t, "alert_applied", "group", "cond")] == [
        ("cond", "E0"), ("group", "G0"), ("cond", "E1"), ("cond", "E2"),
        ("alert_applied", "S0")]

    # Q5: reset_mission_state clears groups and conditions, reset_sdk_
    # globals the alerts, and neither the other's.
    t = diff.run(_CASES["swaps"], live)
    q = queues(t)
    assert q[3] == ((("S0", 2),), (), ())
    assert q[4] == ((), (), ())
    assert q[8] == ((), ("G1",), ("E1",))
    assert q[9] == ((), (), ())

    def alive(t):
        return [r[1] for r in t if r[0] == "alive"]

    # I1: alive exactly while queued; the tick, the boundary and the swaps
    # free what they drop.
    t = diff.run(_CASES["lifetime_drains"], live, collect=True)
    assert alive(t) == [("F0.alert",), ("F0.alert", "F1.group"),
                        ("F0.alert", "F1.group", "F2.cond"), (),
                        ("F3.cond",), ()]
    t = diff.run(_CASES["lifetime_swaps"], live, collect=True)
    assert alive(t)[3:] == [("F0.alert",), ()]
    # The ship's armed raise never fires (Ruling OVR-1), so that tick
    # drains both batches (F0 and F1 freed); a raising group drain drops
    # its batch (F2) while the conditions wait (F3); a raising condition
    # drain leaves the rest queued (F4 alive until the next tick).
    t = diff.run(_CASES["lifetime_raised_drains"], live, collect=True)
    a = alive(t)
    assert a[4] == ()
    assert a[9] == ("F3.cond",)
    assert a[13] == ("F4.cond",)
    assert a[14] == ()
    assert t[-1] == ("alive_end", ())

    # I2: groups run their batch on past a mid-drain swap (what the
    # handler posts after it waits for the next tick); the condition drain
    # stops at the swap. S0's armed swap never runs (Ruling OVR-1), so the
    # tick delivers G0 and E0 and applies both levels.
    t = diff.run(_CASES["swap_in_alert_handler"], live)
    assert [r[:2] for r in rows(t, "alert_applied", "group", "cond",
                                 "react")] == [
        ("group", "G0"), ("cond", "E0"), ("alert_applied", "S0"),
        ("alert_applied", "S1")]
    t = diff.run(_CASES["swap_in_group_handler"], live)
    assert [r[:2] for r in rows(t, "alert_applied", "group", "cond")] == [
        ("group", "G0"), ("group", "G1"), ("alert_applied", "S0"),
        ("group", "G2")]
    t = diff.run(_CASES["swap_in_cond_handler"], live)
    assert [r[1] for r in rows(t, "cond")] == ["E0", "E2"]

    # M1: inside the scope the boundary drains nothing, nor does the scope
    # exit; the plain boundary does.
    t = diff.run(_CASES["scoped_boundary_defers"], live)
    assert queues(t)[1] == ((), (), ("E0",))
    assert queues(t)[2] == ((), (), ())
    assert [r[1] for r in rows(t, "cond")] == ["E0", "E1", "E2"]
    assert rows(t, "cond")[1:] == [r for r in rows(t, "cond")
                                   if r[1] in ("E1", "E2")]

    # L3: the event after the replacement goes through the new AddEvent,
    # and each event arrives whole.
    t = diff.run(_CASES["add_event_replaced_mid_drain"], live)
    ct = live.cond_types
    assert rows(t, "group", "cond") == [
        ("group", "G0", et_g, "G0", None, None, "A"),
        ("group", "G1", et_g, "G1", None, None, "B"),
        ("cond", "E0", ct[0], None, None, None, "B"),
        ("cond", "E1", ct[1], "S1", "G1", 7, "A"),
        ("cond", "E2", ct[2], None, "S2", "e2", "A")]


# -- the alert drain's two rules under Ruling OVR-1 --------------------------

def _post_alert_event(ship, level):
    """ET_SET_ALERT_LEVEL to `ship` through the real AddEvent (its chain
    passes: ShipClass.ProcessEvent queues the level)."""
    import App
    evt = App.TGIntEvent_Create()
    evt.SetDestination(ship)
    evt.SetEventType(App.ET_SET_ALERT_LEVEL)
    evt.SetInt(level)
    App.g_kEventManager.AddEvent(evt)


def test_the_alert_drain_raise_loses_the_rest_of_the_batch():
    """Q1 (no try): a raise from the C SetAlertLevel -- a level past int64,
    its counted TypeError -- drops the rest of the taken batch and
    propagates out of the tick before the groups drain."""
    import App
    import _dauntless_host as _h
    from engine.appc.ships import ShipClass
    s0, s1 = ShipClass(), ShipClass()
    group = App.ObjectGroup()
    group.SetEventFlag(App.ObjectGroup.GROUP_CHANGED)
    s1.SetAlertLevel(0)
    before = (s0.GetAlertLevel(), s1.GetAlertLevel())
    try:
        _post_alert_event(s0, 2 ** 64)
        _post_alert_event(s1, 1)
        group.RemoveName(diff._ABSENT_NAME)
        assert [lv for _s, lv in _h.tickq_snapshot("alerts")] == [2 ** 64, 1]
        with pytest.raises(TypeError, match="cannot hold int"):
            _h.tickq_drain()
        assert (s0.GetAlertLevel(), s1.GetAlertLevel()) == before
        assert before[1] == 0
        assert _h.tickq_snapshot("alerts") == []
        assert _h.tickq_snapshot("groups") == [group]
    finally:
        for kind in ("alerts", "groups", "conditions"):
            _h.tickq_clear(kind)


def test_the_alert_drain_runs_before_the_groups(monkeypatch):
    """Q4: the tick applies the queued levels before it delivers the
    groups: a group's ET_OBJECT_GROUP_CHANGED post (ObjectGroup's Python
    body, a Python caller of AddEvent) already reads the new level."""
    import App
    import _dauntless_host as _h
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    group = App.ObjectGroup()
    group.SetEventFlag(App.ObjectGroup.GROUP_CHANGED)
    seen = []
    real = App.g_kEventManager.AddEvent

    def add_event(evt):
        if evt.GetEventType() == App.ET_OBJECT_GROUP_CHANGED:
            seen.append(ship.GetAlertLevel())
            return None
        return real(evt)
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", add_event)
    try:
        _post_alert_event(ship, 2)
        group.RemoveName(diff._ABSENT_NAME)
        _h.tickq_drain()
        assert seen == [2]
    finally:
        for kind in ("alerts", "groups", "conditions"):
            _h.tickq_clear(kind)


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
    pass. Since Stage 11+12 Task B3 the tick runs the proximity pass
    through its stage driver, ``loop._proximity_pass`` (the C pass, then
    its released reports' compute timer), so the pass is found as that
    call, and the driver is pinned to make the pass's call."""
    from engine.core import loop
    from engine.core.loop import GameLoop
    driver = ast.parse(textwrap.dedent(inspect.getsource(
        loop._proximity_pass))).body[0]
    assert [n for n in ast.walk(driver)
            if _is_call_to("evaluate_proximity_checks")(n)], \
        "loop._proximity_pass no longer runs the proximity pass"
    fn = ast.parse(textwrap.dedent(inspect.getsource(GameLoop.tick))).body[0]
    body = fn.body
    ai = _top_level_index(body, _is_call_to("tick_all_ai"))
    chars = _top_level_index(body, _is_call_to("_pump_bridge_character_queues"))
    prox = _top_level_index(body, _is_call_to("_proximity_pass"))
    assert len(ai) == 1 and len(chars) == 1 and len(prox) == 1, (ai, chars,
                                                                  prox)
    calls = [n for n in ast.walk(fn) if _is_call_to("tickq_drain")(n)]
    assert len(calls) == 1, len(calls)
    at = [i for i, stmt in enumerate(body)
          if isinstance(stmt, ast.Expr) and stmt.value is calls[0]]
    assert len(at) == 1, "tickq_drain is not a bare top-level call"
    assert ai[0] < at[0] < chars[0] < prox[0], (ai, at, chars, prox)


def test_conftest_per_test_reset_clears_the_alerts():
    """tests/conftest.py's autouse reset is a third alert-clear site (the
    retired oracle's clear_at_conftest_reset): since Stage 8d.2 the native
    queue's ``tickq_clear("alerts")``, once, and outside any ``try`` (one
    would hide a missing binding)."""
    import tests.conftest as conftest
    fn = ast.parse(textwrap.dedent(inspect.getsource(
        conftest._reset_leakable_engine_globals_body))).body[0]
    clears = [n for n in ast.walk(fn)
              if _is_call_to("tickq_clear")(n)]
    assert len(clears) == 1, len(clears)
    assert [a.value for a in clears[0].args] == ["alerts"]
    assert not [t for t in ast.walk(fn) if isinstance(t, ast.Try)
                and any(n is clears[0] for n in ast.walk(t))]
