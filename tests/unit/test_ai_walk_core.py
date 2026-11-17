"""The AI walk's core: the skeleton (native App layer Stage 5c Task 5), the
leaf kinds (Task 6) and the containers (Task 7). Spec
docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
R3, R5, R6, R12, R15; plan rulings P1-P3, P6-P8, P11, P12, P19, P21;
pre-flight PF1, PF4. Task 6: PlainAI, PreprocessingAI and BuilderAI walk in
the core, so a settled tree with nothing due makes no bridge op but P21's
root-list ones (and the root start's release of what those pinned), and a
due step is one op (P11). Task 7: PriorityListAI, SequenceAI, RandomAI and
ConditionalAI walk in the core too (a memo hit, a condition read from its
row and the child lists make no op), a condition with no exact int status
is read through the bridge (P14), and one with no row raises (P7).

The walk's dispatch and root end run in a Python-free core
(native/src/combat/src/ai_walk.cc) that holds AI rows by handle; every arm
that needs Python is one bridge op in aitree.cc. What is pinned here, from
Python: the core's constants are ai.py's and objects.py's (R15, R12); a
row-less object reached by the walk raises TypeError naming its type, with
nothing written after it (R3, P7; Review Focus 4); a row-less ship reads
alive and is counted (P8); the TEST-ONLY walk observer (P6); the walk never
calls GetShip; the bridge counts its ops. The gtest suite `AiWalk`
(native/tests/combat/ai_walk_test.cc) pins the core itself with a fake
bridge. Our design throughout: the SDK sees none of it.
"""
import pytest

import _dauntless_host as _h

from engine.appc import ai_driver, native_combat, objects
from engine.appc.ai import (ArtificialIntelligence, ConditionalAI, PlainAI,
                            PreprocessingAI, PriorityListAI, SequenceAI,
                            TGCondition)
from engine.appc.ai_driver import tick_ai

US_ACTIVE = ai_driver.US_ACTIVE
US_DONE = ai_driver.US_DONE


class _Duck:
    """An object with no AiNode row, in a node's child list: it carries the
    attributes the priority list reads before it walks the child, so the
    walk reaches it."""
    _status = US_ACTIVE
    _has_focus = False
    _got_focus_called = False


class _CountingNode(ArtificialIntelligence):
    """A NotStock node (P7: a row-holding type no stock kind covers) whose
    `_DISPATCH_BY_TYPE` handler counts its runs."""

    def __init__(self):
        super().__init__()
        self.runs = 0


def _count_handler(ai, game_time):
    ai.runs += 1
    return US_ACTIVE


class _Foreign:
    """A node double with no row (the 5a duck-typed foreign node)."""
    _status = US_ACTIVE
    _has_focus = False

    def SetActive(self, *a):
        pass

    def SetInactive(self, *a):
        pass


class _Script:
    def Update(self):
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 0.0


def _leaf():
    ai = PlainAI(None, "leaf")
    ai._script_instance = _Script()
    return ai


def _raise(*_a, **_k):
    raise AssertionError("the walk called GetShip")


@pytest.fixture(autouse=True)
def _handlers(monkeypatch):
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _CountingNode,
                        _count_handler)
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _Foreign,
                        lambda ai, t: US_ACTIVE)


def test_us_and_ps_constants_match_ai_py():                       # R15
    c = _h.aitree_constants()
    assert {k: v for k, v in c.items() if k != "DYING_THRESHOLD"} == {
        "US_ACTIVE": 0, "US_DONE": 1, "US_DORMANT": 2,
        "PS_NORMAL": 0, "PS_SKIP_ACTIVE": 1, "PS_SKIP_DORMANT": 2,
        "PS_DONE": 3, "PS_INVALID": 4}
    assert all(getattr(ArtificialIntelligence, k,
                       getattr(PreprocessingAI, k, None)) == v
               for k, v in c.items() if k != "DYING_THRESHOLD")


def test_the_dying_threshold_twin_matches_objects():               # R12
    assert _h.aitree_constants()["DYING_THRESHOLD"] \
        == objects.DYING_THRESHOLD == 1.0e6


def test_a_rowless_node_raises_naming_its_type():           # Review Focus 4
    p = PriorityListAI()
    p._ais = [(1, _Duck())]
    with pytest.raises(TypeError, match="_Duck"):
        tick_ai(p, 0.0)
    assert p._status == US_ACTIVE           # nothing written after the raise
    assert _h.aitree_focus_depth() == 0


def test_a_tree_walked_after_forget_rows_raises():          # Review Focus 4
    n = PlainAI()
    native_combat.forget_rows()
    _h.combat_clear()
    with pytest.raises(TypeError, match="PlainAI"):
        tick_ai(n, 0.0)


def test_a_rowless_ship_reads_alive_and_is_counted():                 # P8
    n = _CountingNode()
    n._ship = object()
    assert _h.combat_dump(n.__dict__["_nslot"])["ain_ship"] == -2
    d = _h.aitree_death_checks()
    tick_ai(n, 0.0)
    assert n.runs == 1 and _h.aitree_death_checks() - d == 1


def test_the_walk_observer_sees_each_root_once_and_is_cleared():      # P6
    root = _leaf()
    seen = []
    _h.aitree_set_walk_observer(seen.append)
    tick_ai(root, 0.0)
    assert seen == [root]
    _h.aitree_set_walk_observer(None)
    tick_ai(root, 1.0)
    assert seen == [root]


def test_the_walk_observer_refuses_a_non_callable():
    with pytest.raises(TypeError):
        _h.aitree_set_walk_observer(3)


def test_get_ship_is_not_called_by_the_walk():                        # P6
    root = _leaf()
    root.GetShip = _raise
    assert tick_ai(root, 0.0) == US_ACTIVE


def test_a_rowless_reached_node_raises_type_error():   # PF1, gates_gone :267
    with pytest.raises(TypeError, match="_Foreign"):
        tick_ai(_Foreign(), 0.0)


def test_a_foreign_result_that_is_no_exact_int_raises(monkeypatch):  # P19
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _CountingNode,
                        lambda ai, t: 1.0)
    with pytest.raises(TypeError, match="lambda"):
        tick_ai(_CountingNode(), 0.0)


def test_the_bridge_counts_its_ops():
    names = {"walks", "bridge_free_walks", "foreign", "timed",
             "lost_focus", "flush_got_focus", "pending_truncate",
             "activation_hook", "root_list", "observe_root", "unpin",
             "eval_conditional", "condition_status", "random_draw",
             "child_entry"}
    before = _h.aitree_bridge_counts()
    assert names <= set(before)
    assert "run_kind" not in before        # Task 7: the transitional op is gone
    tick_ai(_CountingNode(), 0.0)
    after = _h.aitree_bridge_counts()
    delta = {k: after[k] - before[k] for k in after}
    assert delta["walks"] == 1 and delta["foreign"] == 1
    assert delta["root_list"] == 4         # P21: two loads, two stores
    assert delta["bridge_free_walks"] == 0


def test_the_min_due_slot_is_a_double():                              # P12
    ai_driver._walk_min_due_reset()
    ai_driver._note_due(3)
    assert ai_driver._walk_min_due_get() == 3.0
    assert type(ai_driver._walk_min_due_get()) is float
    ai_driver._walk_min_due_reset()


# ── Task 6: the leaf kinds in the core (plan P7, P11, P21) ──────────────────

PS_NORMAL = PreprocessingAI.PS_NORMAL
#: The walk counters, not ops.
_COUNTERS = ("walks", "bridge_free_walks")
#: P21's root-list op (transitional: Task 8 deletes it).
_P21 = ("root_list",)
#: Every op a settled walk may still make before Task 8 (plan P11 ruling):
#: P21's root-list op, and `unpin`, justified as the root start's release of
#: the walk-state pins those root-list ops took the walk before (THE PINS,
#: ai_walk.h; Task 8 then asserts `unpin == 0` on a settled walk). A due
#: step's own count is pinned exactly where it is asserted.
_TRANSITIONAL = _COUNTERS + _P21 + ("unpin",)


class _Every:
    """A script / preprocessor running every `interval` game seconds."""

    def __init__(self, interval, result=None):
        self.interval = interval
        self.result = result
        self.runs = 0

    def Update(self, *_dt):
        self.runs += 1
        return self.result

    def GetNextUpdateTime(self):
        return self.interval


def _pre_over_plain(interval=0.05):
    leaf = PlainAI(None, "leaf")
    leaf._script_instance = _Every(interval, US_ACTIVE)
    pre = PreprocessingAI(None, "pre")
    pre.SetContainedAI(leaf)
    pre.SetPreprocessingMethod(_Every(interval, PS_NORMAL), "Update")
    return pre, leaf


def _delta(d0):
    d1 = _h.aitree_bridge_counts()
    return {k: d1[k] - d0[k] for k in d1}


def test_a_settled_leaf_tree_walk_is_bridge_free():
    pre, leaf = _pre_over_plain()
    for t in range(3):                     # settle: the due arms ran at 0.0
        tick_ai(pre, t * 0.01)
    assert leaf._script_instance.runs == 1
    assert pre._preprocessing_instance.runs == 1
    d0 = _h.aitree_bridge_counts()
    tick_ai(pre, 0.035)                    # nothing due at 0.035
    d = _delta(d0)
    assert {k: v for k, v in d.items() if k not in _TRANSITIONAL and v} == {}
    assert d["walks"] == 2 and d["root_list"] == 4
    assert d["unpin"] <= 2                 # the root start's two lists only


def test_a_due_plain_step_is_one_bridge_op():                         # P11
    leaf = _leaf()
    tick_ai(leaf, 0.0)                     # the GotFocus flush sets the latch
    d0 = _h.aitree_bridge_counts()
    tick_ai(leaf, 1.0)
    d = _delta(d0)
    assert {k: v for k, v in d.items() if k not in _TRANSITIONAL and v} \
        == {"plain_step": 1}


def test_a_due_preprocessing_step_is_one_bridge_op():                 # P11
    pre = PreprocessingAI(None, "pre")
    pre.SetPreprocessingMethod(_Every(0.0, PS_NORMAL), "Update")
    tick_ai(pre, 0.0)                      # the arity probe and the latch
    d0 = _h.aitree_bridge_counts()
    tick_ai(pre, 1.0)
    d = _delta(d0)
    assert {k: v for k, v in d.items() if k not in _TRANSITIONAL and v} \
        == {"preprocess_step": 1}
    assert pre._preprocessing_instance.runs == 2


def test_a_not_due_skip_active_keeps_the_focused_childs_focus_with_no_op():
    """The child first takes focus (a PS_NORMAL step walks it); the
    preprocessor then answers PS_SKIP_ACTIVE, so the child is not walked
    but keeps its focus (`_retain_subtree_focus`); on the next, not-due walk
    the stored answer does the same from the rows, with no op (Task 6 review
    n2: the child holds focus before, so the test shows it kept)."""
    pre, leaf = _pre_over_plain(interval=1.0)
    tick_ai(pre, 0.0)
    assert leaf._script_instance.runs == 1
    assert pre._focused_preprocessors == [pre, leaf] and leaf._has_focus
    pre._preprocessing_instance.result = PreprocessingAI.PS_SKIP_ACTIVE
    tick_ai(pre, 1.0)                      # due: answers SKIP_ACTIVE
    assert pre._preprocessing_instance.runs == 2
    assert leaf._script_instance.runs == 1
    assert pre._focused_preprocessors == [pre, leaf]
    d0 = _h.aitree_bridge_counts()
    tick_ai(pre, 1.5)                      # not due: the stored answer
    d = _delta(d0)
    assert {k: v for k, v in d.items() if k not in _TRANSITIONAL and v} == {}
    assert leaf._script_instance.runs == 1
    assert pre._focused_preprocessors == [pre, leaf] and leaf._has_focus


def test_a_contained_cycle_raises_recursion_error():
    pre = PreprocessingAI(None, "loop")
    pre._contained_ai = pre
    with pytest.raises(RecursionError):
        tick_ai(pre, 0.0)
    assert _h.aitree_focus_depth() == 0
    pre._contained_ai = None


# ── Task 7: the containers in the core (plan P7, P14; Review Focus 5) ──────

class _Counted:
    """An EvalFunc recording its arguments. It exposes a pure function's
    ``__code__`` and ``__globals__``, so ``_memoisable_evalfunc`` admits it
    (test_ai_node_memos.py's pattern; a closure would be declined)."""

    def __init__(self, result=US_ACTIVE):
        self.args = []
        self.result = result

    @staticmethod
    def _pure(*statuses):
        return 1

    @property
    def __code__(self):
        return self._pure.__code__

    @property
    def __globals__(self):
        return self._pure.__globals__

    def __call__(self, *args):
        self.args.append(args)
        return self.result


def _conditional(conds, fn):
    ai = ConditionalAI()
    for c in conds:
        ai.AddCondition(c)
    ai.SetEvaluationFunction(fn)
    return ai


@pytest.mark.parametrize("value", [True, 2.0])
def test_a_non_exact_condition_status_is_read_through_the_bridge(value):
    """P14 (Review Focus 5): a condition whose `_status` is not exactly an
    int (a bool, a float) has no exact row value, so the walk reads it
    through the bridge, once, and the EvalFunc gets the Python value."""
    c = TGCondition()
    c._status = value
    f = _Counted()
    ai = _conditional([c], f)
    d0 = _h.aitree_bridge_counts()
    ai_driver._refresh_conditional_status(ai)
    d = _delta(d0)
    assert d["condition_status"] == 1 and d["eval_conditional"] == 1
    assert f.args == [(value,)] and type(f.args[0][0]) is type(value)
    assert ai._status == US_ACTIVE


def test_an_exact_condition_status_is_read_from_its_row():
    c = TGCondition()
    c._status = 1
    f = _Counted()
    ai = _conditional([c], f)
    ai_driver._refresh_conditional_status(ai)
    d0 = _h.aitree_bridge_counts()
    ai_driver._refresh_conditional_status(ai)          # a memo hit
    d = _delta(d0)
    assert d["condition_status"] == 0 and d["eval_conditional"] == 0
    assert f.args == [(1,)]


class _Plain(PlainAI):
    pass


def test_a_settled_container_tree_walk_is_bridge_free():
    """PriorityList > Conditional (memoised EvalFunc) > Sequence > Plain:
    once settled, a walk with nothing due makes no op but P21's (Task 7:
    the containers, the condition reads and the memo hit are the core's)."""
    leaf = PlainAI(None, "leaf")
    leaf._script_instance = _Every(1.0, US_ACTIVE)
    seq = SequenceAI(None, "seq")
    seq.AddAI(leaf)
    seq.SetLoopCount(-1)
    c = TGCondition()
    c._status = 1
    gate = _conditional([c], _Counted())
    gate.SetContainedAI(seq)
    root = PriorityListAI(None, "root")
    root.AddAI(gate, 0)
    for t in range(3):                     # settle: the leaf ran at 0.0
        tick_ai(root, t * 0.01)
    assert leaf._script_instance.runs == 1
    assert gate._evaluation_function.args == [(1,)]
    d0 = _h.aitree_bridge_counts()
    tick_ai(root, 0.5)
    d = _delta(d0)
    assert {k: v for k, v in d.items() if k not in _TRANSITIONAL and v} == {}
    assert d["walks"] == 4 and d["root_list"] == 4
    assert root._focused_preprocessors == [leaf]
    assert root._active_nodes == [root, gate, seq, leaf]


def test_a_container_forwarder_runs_the_core():
    """aitree_run's container names reach the core (Task 7): the
    `_tick_*` forwarders `_timed_dispatch` calls."""
    leaf = _leaf()
    root = PriorityListAI(None, "root")
    root.AddAI(leaf, 0)
    before = _h.aitree_walk_counts()
    assert ai_driver._tick_priority_list(root, 0.0) == US_ACTIVE
    after = _h.aitree_walk_counts()
    assert after[2] - before[2] == 1        # one native priority-list run


class _Switching:
    """A leaf script that turns the breakdown on when it runs (once)."""

    def __init__(self):
        self.runs = 0

    def Update(self):
        self.runs += 1
        if self.runs == 1:
            ai_driver._AI_BREAKDOWN = {}
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 0.0


def test_the_breakdown_is_read_once_per_roster_run(monkeypatch):
    """R15 (Task 7): the roster reads `_AI_BREAKDOWN` once, in its
    prologue, and hands that read to every root walk of the run: a script
    turning the breakdown on mid-run is seen from the next run on, never by
    a later ship of the same run (the oracle reads it at each dispatch; a
    diagnostic only)."""
    from engine.appc.ships import ShipClass
    from tests.helpers.ai_rows import roster_sets
    timed = []
    monkeypatch.setattr(ai_driver, "_AI_BREAKDOWN", None)
    monkeypatch.setattr(ai_driver, "_AI_TICKS", [0], raising=False)
    monkeypatch.setattr(ai_driver, "_timed_dispatch",
                        lambda h, ai, t: timed.append(ai) or US_ACTIVE)

    def ship(name, script):
        leaf = PlainAI(None, name)
        leaf._script_instance = script
        s = ShipClass()
        s.SetName(name)
        s.SetAI(leaf)
        return s, leaf
    a, a_root = ship("A", _Switching())
    b, b_root = ship("B", _Script())
    roster_sets(monkeypatch, [("S", [a, b])])
    ai_driver.tick_all_ai(0.0)
    assert a_root._script_instance.runs == 1
    assert timed == []                     # B's walk used the run's read
    ai_driver.tick_all_ai(1.0)
    assert timed == [a_root, b_root]       # the next run read it on
