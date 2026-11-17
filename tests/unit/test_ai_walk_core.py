"""The AI walk's core, skeleton (native App layer Stage 5c Task 5; spec
docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
R3, R5, R6, R12, R15; plan rulings P1-P3, P6-P8, P12, P19, P21; pre-flight
PF1, PF4).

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
from engine.appc.ai import (ArtificialIntelligence, PlainAI,
                            PreprocessingAI, PriorityListAI)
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
    names = {"walks", "bridge_free_walks", "run_kind", "foreign", "timed",
             "lost_focus", "flush_got_focus", "pending_truncate",
             "activation_hook", "root_list", "observe_root", "unpin"}
    before = _h.aitree_bridge_counts()
    assert names <= set(before)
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
