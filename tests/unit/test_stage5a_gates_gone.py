"""Stage 5a Task 6c: the walk's last gates on our own surface are gone.

Spec docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md
R1 (the Appc contract: no per-call gate honouring a Python override of an
App method), §2 item 6; R1. Our design: the SDK sees none
of this.

* A ``TGCondition``'s status is read by the native walk from ``_status``
  (``TGCondition.GetStatus``'s body); its ``GetStatus`` is never called, so
  an override, an instance attribute or a class patch of it is not seen.
* An ``ArtificialIntelligence``'s ``SetActive`` / ``SetInactive`` edge is
  native: the walk truth-tests ``_is_active_in_tree``, stores it and calls
  ``_on_activated`` / ``_on_deactivated`` only on an edge; the node's
  ``SetActive`` / ``SetInactive`` are never called.
* A node with no AiNode row is no longer dispatched at all: since Stage 5c
  Task 5 (plan P7, spec R3) the walk raises TypeError naming its type; and
  since Task 7 a condition with no Condition row raises the same way (5a's
  P2 type-test arm, which called a test double's own ``GetStatus``, is
  gone).
"""
import pytest

import _dauntless_host as _h

from engine.appc import ai_driver
from engine.appc.ai import (
    ArtificialIntelligence, ConditionalAI_Create, ConditionScript, PlainAI,
    PriorityListAI_Create, TGCondition)
from tests.helpers import ai_fields

US_ACTIVE = ai_driver.US_ACTIVE
US_DONE = ai_driver.US_DONE
US_DORMANT = ai_driver.US_DORMANT


class _Boom(Exception):
    pass


class _Script:
    """A leaf script counting its Updates."""

    def __init__(self):
        self.runs = 0

    def Update(self):
        self.runs += 1
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 0.0


def _leaf(cls=PlainAI, name="leaf"):
    ai = cls(None, name)
    ai_fields.set(ai, "_script_instance", _Script())
    return ai


def _gated(conds, eval_fn, contained, name="gate"):
    node = ConditionalAI_Create(None, name)
    for c in conds:
        node.AddCondition(c)
    if eval_fn is not None:
        node.SetEvaluationFunction(eval_fn)
    node.SetContainedAI(contained)
    return node


def _pure(a, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
    return ACTIVE if a else DORMANT


def _reads():
    """Process-lifetime count of condition statuses the native evaluation
    read from ``_status`` (``aitree_conditional_counts()[1]``)."""
    return _h.aitree_conditional_counts()[1]


# ── GetStatus ────────────────────────────────────────────────────────────────

def test_an_overriding_get_status_on_a_tgcondition_is_not_called():
    """A TGCondition subclass whose GetStatus raises: the refresh reads
    ``_status`` and never calls it, on both S2 paths (with and without an
    EvalFunc)."""
    class Own(TGCondition):
        def GetStatus(self):
            raise _Boom("GetStatus must not be called")

    c = Own()
    c.SetStatus(1)
    seen = []

    def EvalFunc(a, seen=seen, ACTIVE=US_ACTIVE):
        seen.append(a)
        return ACTIVE

    ai = _gated([c], EvalFunc, _leaf())
    before = _reads()
    ai_driver._refresh_conditional_status(ai)
    assert seen == [1] and ai_fields.attr(ai, "_status") == US_ACTIVE
    bare = _gated([Own()], None, _leaf(), "bare")
    ai_fields.set(bare, "_status", 99)
    ai_driver._refresh_conditional_status(bare)
    assert ai_fields.attr(bare, "_status") == US_DORMANT
    assert _reads() - before == 2


def test_a_class_patch_of_get_status_is_not_called_by_the_walk(monkeypatch):
    """TGCondition.GetStatus patched on the class to raise: the walk
    (``_tick_conditional``'s reads, the priority list's refresh) reads
    ``_status``, so the gated leaf runs."""
    def boom(self):
        raise _Boom("patched GetStatus must not be called")
    monkeypatch.setattr(TGCondition, "GetStatus", boom)
    c = TGCondition()
    ai_fields.set(c, "_status", 1)
    leaf = _leaf()
    root = PriorityListAI_Create(None, "root")
    root.AddAI(_gated([c], _pure, leaf), 0)
    assert ai_driver.tick_ai(root, 0.0) == US_ACTIVE
    assert leaf._script_instance.runs == 1
    ai_fields.set(c, "_status", 0)
    ai_driver.tick_ai(root, 1.0)
    assert leaf._script_instance.runs == 1


class _Duck:
    """A condition double with no Condition row (not a TGCondition)."""

    def GetStatus(self):
        raise _Boom("a row-less condition's GetStatus must not be called")

    def AddHandler(self, _owner):
        pass


def test_a_rowless_condition_raises_type_error():
    """Stage 5c Task 7 (plan P7, spec R3; pre-flight PF1, replacing 5a's P2
    type-test arm): a condition with no Condition row, reached by the
    walk's status read, raises TypeError naming its type, on both S2 paths
    (with and without an EvalFunc); its GetStatus is never called, and the
    node's status is not written."""
    ai = ConditionalAI_Create(None, "duck")
    ai_fields.set(ai, "_conditions", [_Duck()])
    ai_fields.set(ai, "_status", 42)
    with pytest.raises(TypeError, match="_Duck"):
        ai_driver._refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == 42
    ai.SetEvaluationFunction(_pure)
    with pytest.raises(TypeError, match="_Duck"):
        ai_driver._refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == 42


# ── SetActive / SetInactive ──────────────────────────────────────────────────

class _CountingHooks:
    """A ConditionScript's SDK instance: logs the Activate / Deactivate
    ConditionalAI's C ``_on_activated`` / ``_on_deactivated`` reach through
    the condition's C SetActive / SetInactive (Ruling OVR-1: a condition
    subclass's own SetActive is never called by the walk)."""

    def __init__(self, calls):
        self.calls = calls

    def Activate(self):
        self.calls.append("on")

    def Deactivate(self):
        self.calls.append("off")


def _CountingCond(status):
    cond = ConditionScript()
    cond.calls = []
    ai_fields.set(cond, "_instance", _CountingHooks(cond.calls))
    cond.SetStatus(status)
    return cond


def test_an_edge_runs_on_activated_once():
    """A ConditionalAI picked, held, dropped and held dropped by its
    priority list: each of its conditions gets SetActive once on the way in
    and SetInactive once on the way out, however many reconciliations it
    stays in (or out); the reconcile counter's fourth slot counts the
    no-edge tests."""
    c1, c2 = _CountingCond(1), _CountingCond(1)

    def Gate(a, b, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
        return ACTIVE if a else DORMANT
    gate = _gated([c1, c2], Gate, _leaf(name="gated"))
    root = PriorityListAI_Create(None, "root")
    root.AddAI(gate, 0)
    root.AddAI(_leaf(name="fallback"), 1)
    before = tuple(_h.aitree_reconcile_counts())
    for t in range(4):
        ai_driver.tick_ai(root, float(t))
    assert c1.calls == ["on"] and c2.calls == ["on"]
    assert ai_fields.attr(gate, "_is_active_in_tree") is True
    c1.SetStatus(0)
    for t in range(4, 8):
        ai_driver.tick_ai(root, float(t))
    assert c1.calls == ["on", "off"] and c2.calls == ["on", "off"]
    assert ai_fields.attr(gate, "_is_active_in_tree") is False
    after = tuple(_h.aitree_reconcile_counts())
    # 8 walks: root + gate + gated leaf reached on 4, root + fallback on 4
    # (20 SetActive tests), and gate + gated left once (2 SetInactive
    # tests). Edges: root, gate, gated, fallback in; gate, gated out.
    assert after[2] - before[2] == 8
    assert after[3] - before[3] == (20 + 2) - 6


def test_an_overriding_set_active_on_an_ai_node_is_not_called():
    """An ArtificialIntelligence subclass whose SetActive / SetInactive
    raise: the walk's reconciliation never calls them; the edge runs
    natively and runs the C ``_on_activated`` / ``_on_deactivated`` of the
    node's kind, never the subclass's own (Ruling OVR-1); a Python caller
    still reaches them."""
    hooks = []

    class Loud(PlainAI):
        def SetActive(self):
            raise _Boom("SetActive must not be called")

        def SetInactive(self):
            raise _Boom("SetInactive must not be called")

        def _on_activated(self):
            hooks.append("activated")

        def _on_deactivated(self):
            hooks.append("deactivated")

    cond = TGCondition()
    cond.SetStatus(1)
    loud = _leaf(Loud, "loud")
    root = PriorityListAI_Create(None, "root")
    root.AddAI(_gated([cond], _pure, loud), 0)
    root.AddAI(_leaf(name="fallback"), 1)
    ai_driver.tick_ai(root, 0.0)
    ai_driver.tick_ai(root, 1.0)
    assert hooks == [] and ai_fields.attr(loud, "_is_active_in_tree") is True
    cond.SetStatus(0)
    ai_driver.tick_ai(root, 2.0)
    ai_driver.tick_ai(root, 3.0)
    assert hooks == [] and ai_fields.attr(loud, "_is_active_in_tree") is False
    loud._on_activated()
    loud._on_deactivated()
    assert hooks == ["activated", "deactivated"]
    assert ai_fields.attr(loud, "_is_active_in_tree") is False


class _Foreign:
    """A node double outside ArtificialIntelligence (5a's duck-typed foreign
    node): it has no AiNode row."""
    _status = US_ACTIVE
    _has_focus = False
    _contained_ai = None

    def __init__(self):
        self.calls = []

    def SetActive(self, *a):
        self.calls.append("SetActive")

    def SetInactive(self, *a):
        self.calls.append("SetInactive")


def test_a_rowless_reached_node_raises_type_error(monkeypatch):
    """Stage 5c P7 / spec R3 (pre-flight PF1; replaces 5a's
    test_a_foreign_non_ai_node_has_its_set_active_called): the type-test arm
    that called a non-AI node's own SetActive / SetInactive is gone. An
    object with no AiNode row reached by the walk raises TypeError naming
    its type, and none of its methods is called."""
    assert not isinstance(_Foreign(), ArtificialIntelligence)
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _Foreign,
                        lambda ai, t: US_ACTIVE)
    node = _Foreign()
    with pytest.raises(TypeError, match="_Foreign"):
        ai_driver.tick_ai(node, 0.0)
    assert node.calls == []
    # A root's list (read by the root end) refuses one at the write since
    # Stage 5c Task 8 (R10: the list is AiNode handles in the root's row),
    # so the root end never meets one.
    root = _leaf(name="root")
    with pytest.raises(TypeError, match="_Foreign"):
        ai_fields.set(root, "_active_nodes", [node])
    assert ai_driver.tick_ai(root, 1.0) == US_ACTIVE
    assert ai_fields.attr(root, "_active_nodes") == [root]
    assert node.calls == []


def test_a_subclass_shadowing_is_active_in_tree_is_not_what_the_walk_reads():
    """``_is_active_in_tree`` is a record member (C runtime phase 2 Task 17;
    owned by the row since native App layer Stage 5c Task 2): the native
    edge reads and writes the record, so a subclass's property of that name
    is never asked (before Task 17 it was refused at construction, PF2,
    for the same reason)."""

    class Described(PlainAI):
        @property
        def _is_active_in_tree(self):
            return False

        @_is_active_in_tree.setter
        def _is_active_in_tree(self, v):
            pass
    for cls in (Described, PlainAI):
        node = _leaf(cls, "n")
        assert ai_fields.get(node, "_is_active_in_tree") is False
        ai_driver.tick_ai(node, 0.0)
        assert ai_fields.get(node, "_is_active_in_tree") is True
        assert "_is_active_in_tree" not in node.__dict__  # owned-guard: a member
