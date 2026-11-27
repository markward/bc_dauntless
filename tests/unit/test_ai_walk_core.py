"""The AI walk's core: the skeleton (native App layer Stage 5c Task 5), the
leaf kinds (Task 6), the containers (Task 7), and the root lists and roster
by handle (Task 8). Spec
docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
R3, R5, R6, R10-R12, R15; plan rulings P1-P3, P6-P8, P11, P12, P19, P20;
pre-flight PF1, PF4, PF6. Task 6: PlainAI, PreprocessingAI and BuilderAI
walk in the core, and a due step is one op (P11). Task 7:
PriorityListAI, SequenceAI, RandomAI and ConditionalAI walk in the core too
(a memo hit, a condition read from its row and the child lists make no
op), a condition with no exact int status is read through the bridge
(P14), and one with no row raises (P7). Task 8: the root's
`_focused_preprocessors` / `_active_nodes` live in its row with a keep
tuple (R10; the root left out of its own keep, P20), so a settled tree
with nothing due makes no bridge op at all; the roster reads each ship's
`ai_root` (R11: GetAI only for an AI with no row, `get_ai`), reads its
globals once (R15), sends the US_DONE tail to `root_done`, and takes no
ship reference for a walk that made no op.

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
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import weakref

import pytest

import _dauntless_host as _h

from engine.appc import ai_driver, native_combat, objects
from engine.appc.ai import (ArtificialIntelligence, ConditionalAI, PlainAI,
                            PreprocessingAI, PriorityListAI, RandomAI,
                            SequenceAI, TGCondition)
from engine.appc.ai_driver import tick_ai
from tests.helpers import ai_fields
from tests.helpers import ship_members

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
    ai_fields.set(ai, "_script_instance", _Script())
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
    ai_fields.set(p, "_ais", [(1, _Duck())])
    with pytest.raises(TypeError, match="_Duck"):
        tick_ai(p, 0.0)
    assert ai_fields.attr(p, "_status") == US_ACTIVE           # nothing written after the raise
    assert _h.aitree_focus_depth() == 0


def test_a_tree_walked_after_forget_rows_still_walks():     # Review Focus 4
    """C runtime phase 2 Task 17: a node's record is a native object the
    per-test reset keeps (not a mirror row), so a tree built before it walks
    after it; a node whose __init__ never ran has none: R3's TypeError."""
    n = PlainAI()
    native_combat.forget_rows()
    _h.combat_clear()
    assert tick_ai(n, 0.0) == US_ACTIVE
    with pytest.raises(TypeError, match="PlainAI"):
        tick_ai(PlainAI.__new__(PlainAI), 0.0)


def test_a_rowless_ship_reads_alive_and_is_counted():                 # P8
    n = _CountingNode()
    ai_fields.set(n, "_ship", object())
    assert _h.combat_dump(handle_of(n))["ain_ship"] == -2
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
             "focus_hook", "condition_hook", "observe_root", "unpin",
             "eval_conditional", "random_draw",
             "child_entry", "store_root_keep", "get_ai", "root_done",
             "held_ships", "tree_nodes"}
    before = _h.aitree_bridge_counts()
    assert names <= set(before)
    # Stage 7c Task 3: P14's op is gone (a condition status is the row's
    # int, OwnedScalar(int)).
    assert "condition_status" not in before
    assert "run_kind" not in before        # Task 7: the transitional op is gone
    assert "root_list" not in before       # Task 8: P21's op is gone
    # Stage 9+10 Task B2: the focus queue, flush and cut are the core's;
    # LostFocus / GotFocus are the one `focus_hook` op
    for gone in ("lost_focus", "flush_got_focus", "pending_truncate",
                 "queue_got_focus"):
        assert gone not in before, gone
    # Ruling OVR-1: a node's / a condition's own hook is never called, and
    # nothing is decided again: their ops are gone
    for gone in ("activation_hook", "condition_activate", "condition_super",
                 "refresh_verdict"):
        assert gone not in before, gone
    tick_ai(_CountingNode(), 0.0)
    after = _h.aitree_bridge_counts()
    delta = {k: after[k] - before[k] for k in after}
    assert delta["walks"] == 1 and delta["foreign"] == 1
    assert delta["store_root_keep"] == 2   # R10: both lists set the first time
    assert delta["bridge_free_walks"] == 0


def test_the_min_due_slot_is_a_double():                              # P12
    ai_driver._walk_min_due_reset()
    ai_driver._note_due(3)
    assert ai_driver._walk_min_due_get() == 3.0
    assert type(ai_driver._walk_min_due_get()) is float
    ai_driver._walk_min_due_reset()


# ── Task 6: the leaf kinds in the core (plan P7, P11) ───────────────────────

PS_NORMAL = PreprocessingAI.PS_NORMAL
#: The walk counters, not ops. Since Task 8 (P21's root-list op gone) a
#: settled walk makes no op at all, `unpin` included (Task 6 review o1);
#: `unpin` is THE PINS' permanent release op (P3), counted exactly where a
#: due step's walk makes one.
#: The counts that are not ops: the walks, and every call into Python the
#: host walk made (Task 9's `python_calls`; a due step makes some, a settled
#: walk none -- asserted where it matters).
_COUNTERS = ("walks", "bridge_free_walks", "python_calls")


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
    ai_fields.set(leaf, "_script_instance", _Every(interval, US_ACTIVE))
    pre = PreprocessingAI(None, "pre")
    pre.SetContainedAI(leaf)
    pre.SetPreprocessingMethod(_Every(interval, PS_NORMAL), "Update")
    return pre, leaf


#: ``aitree_bridge_counts()``'s gauges (Stage 11+12 Task B4, THE OPS PER
#: TICK): not counts, so out of every delta.
_GAUGES = ("ops_last_tick", "ops_max_tick")


def _delta(d0):
    d1 = _h.aitree_bridge_counts()
    return {k: d1[k] - d0[k] for k in d1 if k not in _GAUGES}


def test_a_settled_leaf_tree_walk_is_bridge_free():
    pre, leaf = _pre_over_plain()
    for t in range(3):                     # settle: the due arms ran at 0.0
        tick_ai(pre, t * 0.01)
    assert leaf._script_instance.runs == 1
    assert pre._preprocessing_instance.runs == 1
    d0 = _h.aitree_bridge_counts()
    tick_ai(pre, 0.035)                    # nothing due at 0.035
    d = _delta(d0)
    assert {k: v for k, v in d.items() if k not in _COUNTERS and v} == {}
    assert d["walks"] == d["bridge_free_walks"] == 2
    assert d["unpin"] == 0
    assert d["python_calls"] == 0


def test_a_due_plain_step_is_one_bridge_op():                         # P11
    leaf = _leaf()
    tick_ai(leaf, 0.0)                     # the GotFocus flush sets the latch
    d0 = _h.aitree_bridge_counts()
    tick_ai(leaf, 1.0)
    d = _delta(d0)
    # The step, and the root start's release (THE PINS, P3) of the two
    # walk-state lists the previous walk's ops pinned (a direct tick_ai
    # keeps its walk state until the next root walk).
    assert {k: v for k, v in d.items() if k not in _COUNTERS and v} \
        == {"plain_step": 1, "unpin": 2}
    assert d["python_calls"] > 0           # the step's script calls


def test_a_due_preprocessing_step_is_one_bridge_op():                 # P11
    pre = PreprocessingAI(None, "pre")
    pre.SetPreprocessingMethod(_Every(0.0, PS_NORMAL), "Update")
    tick_ai(pre, 0.0)                      # the arity probe and the latch
    d0 = _h.aitree_bridge_counts()
    tick_ai(pre, 1.0)
    d = _delta(d0)
    # The step, the root start's release of the previous walk's two pinned
    # lists, and the visit's exit (its locals record, THE VISIT LOCALS).
    assert {k: v for k, v in d.items() if k not in _COUNTERS and v} \
        == {"preprocess_step": 1, "unpin": 3}
    assert d["python_calls"] > 0           # the preprocessor's calls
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
    assert ai_fields.attr(pre, "_focused_preprocessors") == [pre, leaf] and ai_fields.attr(leaf, "_has_focus")
    pre._preprocessing_instance.result = PreprocessingAI.PS_SKIP_ACTIVE
    tick_ai(pre, 1.0)                      # due: answers SKIP_ACTIVE
    assert pre._preprocessing_instance.runs == 2
    assert leaf._script_instance.runs == 1
    assert ai_fields.attr(pre, "_focused_preprocessors") == [pre, leaf]
    _h.aitree_release_walk_state()         # the due walk's pins go now
    d0 = _h.aitree_bridge_counts()
    tick_ai(pre, 1.5)                      # not due: the stored answer
    d = _delta(d0)
    assert {k: v for k, v in d.items() if k not in _COUNTERS and v} == {}
    assert leaf._script_instance.runs == 1
    assert ai_fields.attr(pre, "_focused_preprocessors") == [pre, leaf] and ai_fields.attr(leaf, "_has_focus")


def test_a_contained_cycle_raises_recursion_error():
    pre = PreprocessingAI(None, "loop")
    ai_fields.set(pre, "_contained_ai", pre)
    with pytest.raises(RecursionError):
        tick_ai(pre, 0.0)
    assert _h.aitree_focus_depth() == 0
    ai_fields.set(pre, "_contained_ai", None)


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


@pytest.mark.parametrize("value,stored", [(True, 1), (2.0, 2)])
def test_a_bool_or_integral_status_is_the_rows_int(value, stored):
    """Stage 7c Task 3 (spec §9 trap 4): a condition's `_status` is
    OwnedScalar(int), so a bool or an integral float is stored as its int
    and the walk reads the row (P14's bridge read is gone): the EvalFunc
    gets the int."""
    c = TGCondition()
    ai_fields.set(c, "_status", value)
    f = _Counted()
    ai = _conditional([c], f)
    d0 = _h.aitree_bridge_counts()
    ai_driver._refresh_conditional_status(ai)
    d = _delta(d0)
    assert d["eval_conditional"] == 1
    assert f.args == [(stored,)] and type(f.args[0][0]) is int
    assert ai_fields.attr(ai, "_status") == US_ACTIVE


def test_an_exact_condition_status_is_read_from_its_row():
    c = TGCondition()
    ai_fields.set(c, "_status", 1)
    f = _Counted()
    ai = _conditional([c], f)
    ai_driver._refresh_conditional_status(ai)
    d0 = _h.aitree_bridge_counts()
    ai_driver._refresh_conditional_status(ai)          # a memo hit
    d = _delta(d0)
    assert d["eval_conditional"] == 0
    assert f.args == [(1,)]


class _Plain(PlainAI):
    pass


def test_a_settled_container_tree_walk_is_bridge_free():
    """PriorityList > Conditional (memoised EvalFunc) > Sequence > Plain:
    once settled, a walk with nothing due makes no op (Task 7:
    the containers, the condition reads and the memo hit are the core's)."""
    leaf = PlainAI(None, "leaf")
    ai_fields.set(leaf, "_script_instance", _Every(1.0, US_ACTIVE))
    seq = SequenceAI(None, "seq")
    seq.AddAI(leaf)
    seq.SetLoopCount(-1)
    c = TGCondition()
    ai_fields.set(c, "_status", 1)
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
    assert {k: v for k, v in d.items() if k not in _COUNTERS and v} == {}
    assert d["walks"] == d["bridge_free_walks"] == 4
    assert ai_fields.attr(root, "_focused_preprocessors") == [leaf]
    assert ai_fields.attr(root, "_active_nodes") == [root, gate, seq, leaf]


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
        ai_fields.set(leaf, "_script_instance", script)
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


# ── Task 8: the root lists in rows (R10, P20); the roster by handle (R11,
# R15) ─────────────────────────────────────────────────────────────────────

class _Runs:
    """A leaf script due every `interval` game seconds, counting its runs
    and running `then` (once per run) when given."""

    def __init__(self, interval=1.0, then=None):
        self.interval = interval
        self.then = then
        self.runs = 0

    def Update(self):
        self.runs += 1
        if self.then is not None:
            self.then()
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return self.interval


def _rostered(monkeypatch, *names, sleep=0, then=None, interval=1.0):
    """A ShipClass per name, each with a PlainAI root running a `_Runs`
    script (due every `interval`), the whole roster (one set). `sleep`:
    AI_MAX_SLEEP_TICKS."""
    from engine.appc.ships import ShipClass
    from tests.helpers.ai_rows import roster_sets
    monkeypatch.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", sleep)
    ships = []
    for name in names:
        leaf = PlainAI(None, name + "L")
        leaf._script_instance = _Runs(interval,
                                      then.get(name) if then else None)
        s = ShipClass()
        s.SetName(name)
        s.SetAI(leaf)
        ships.append(s)
    roster_sets(monkeypatch, [("S", ships)])
    return ships


def _runs(ship):
    return ship_members.get(ship, "_ai")._script_instance.runs


def _row(node):
    return _h.combat_dump(handle_of(node))


def test_root_lists_read_back_as_fresh_lists_and_deactivate_resets_them():
    """R10: the lists live in the root's row (ain_focused / ain_active);
    a read is a fresh list of the members; ships' teardown writes []."""
    from engine.appc.ships import ShipClass
    root = _leaf()
    with pytest.raises(AttributeError):
        ai_fields.attr(root, "_active_nodes")                 # unset: the oracle's default holds
    assert getattr(root, "_focused_preprocessors", ()) == ()
    tick_ai(root, 0.0)
    a = ai_fields.attr(root, "_active_nodes")
    b = ai_fields.attr(root, "_active_nodes")
    assert a == b == [root] and a is not b and type(a) is list
    assert ai_fields.attr(root, "_focused_preprocessors") == [root]
    row = _row(root)
    assert row["ain_active"] == [handle_of(root)]
    assert row["ain_active_set"] == 1 and row["ain_focused_set"] == 1
    assert "_active_nodes" not in root.__dict__     # owned-guard: the row is the only copy
    _h.aitree_deactivate_tree(root)
    assert ai_fields.attr(root, "_active_nodes") == [] and ai_fields.attr(root, "_focused_preprocessors") == []


def test_a_root_list_member_with_no_row_raises_at_the_write():
    root = _leaf()
    with pytest.raises(TypeError, match="_Duck"):
        ai_fields.set(root, "_active_nodes", [_Duck()])
    with pytest.raises(AttributeError):
        ai_fields.attr(root, "_active_nodes")                 # nothing was written


def test_the_keep_holds_departed_members_until_the_rewrite():
    """The keep tuple holds the members strongly, as the list did: a member
    detached from the tree lives until the next walk's root end rewrites
    the list (R10: the rewrite is the store statement)."""
    import gc
    import weakref
    leaf = _leaf()
    root = PriorityListAI(None, "root")
    root.AddAI(leaf, 0)
    tick_ai(root, 0.0)
    _h.aitree_release_walk_state()         # the walk state holds it no more
    r = weakref.ref(leaf)
    root.RemoveAI(leaf)
    del leaf
    gc.collect()
    assert r() is not None                 # held by the keep
    tick_ai(root, 1.0)
    gc.collect()
    assert r() is None                     # the rewrite released it


def test_a_root_is_not_in_its_own_keep():                              # P20
    root = _leaf()
    tick_ai(root, 0.0)
    assert ai_fields.attr(root, "_active_nodes") == [root]
    assert root.__dict__.get("_active_nodes_keep") == ()
    assert root.__dict__.get("_focused_preprocessors_keep") == ()


def test_an_unchanged_root_list_asks_for_no_keep():                    # R10
    leaf = _leaf()
    root = PriorityListAI(None, "root")
    root.AddAI(leaf, 0)
    d0 = _h.aitree_bridge_counts()
    tick_ai(root, 0.0)
    assert _delta(d0)["store_root_keep"] == 2      # both lists, first set
    keep = root.__dict__["_active_nodes_keep"]
    assert keep == (leaf,)
    d0 = _h.aitree_bridge_counts()
    tick_ai(root, 0.5)
    assert _delta(d0)["store_root_keep"] == 0
    assert root.__dict__["_active_nodes_keep"] is keep


def test_the_roster_reads_ai_root_and_never_calls_get_ai(monkeypatch):
    """R11: the roster reads the ship's `ai_root` row; GetAI is never
    called (an override of it is not seen: the Appc contract)."""
    from engine.appc.ships import ShipClass
    (ship,) = _rostered(monkeypatch, "A")

    def _no(*_a):
        raise AssertionError("the roster called GetAI")
    monkeypatch.setattr(ShipClass, "GetAI", _no)
    ai_driver.tick_all_ai(0.0)
    assert _runs(ship) == 1


def test_a_non_node_ai_slot_asks_get_ai_then_raises_on_walk(monkeypatch):
    """R11 -2 (an AI with no AiNode row): the roster asks GetAI through the
    bridge (`get_ai`), then the walk raises R3's TypeError (P7)."""
    (ship,) = _rostered(monkeypatch, "A")
    ship_members.put(ship, _ai=_Duck())
    assert _row(ship)["ai_root"] == -2
    d0 = _h.aitree_bridge_counts()
    with pytest.raises(TypeError, match="_Duck"):
        ai_driver.tick_all_ai(0.0)
    assert _delta(d0)["get_ai"] == 1


def test_a_done_root_goes_to_the_root_done_op(monkeypatch):
    """The oracle's US_DONE tail: the flag and the still-installed check
    are C, on the rows (Stage 9+10 Task B4), then one op (`root_done`):
    ClearAI."""
    (ship,) = _rostered(monkeypatch, "A")
    root = ship_members.get(ship, "_ai")
    ai_fields.set(root, "_status", ai_driver.US_DONE)
    d0 = _h.aitree_bridge_counts()
    ai_driver.tick_all_ai(0.0)
    assert _delta(d0)["root_done"] == 1
    assert ai_fields.attr(root, "_done_event_fired") is True and ship.GetAI() is None


def test_the_spy_still_sees_each_walk_once(monkeypatch):
    """P6: the native roster calls no GetAI, so the roster-walk spy
    (tests/helpers/ai_walk_spy.py) hears the walk observer instead."""
    from tests.helpers import ai_walk_spy
    (ship,) = _rostered(monkeypatch, "A")
    seen = []
    ai_walk_spy.watch_roster_walks(monkeypatch, [ship], seen.append)
    ai_driver.tick_all_ai(0.0)
    ai_driver.tick_all_ai(1 / 60)
    assert seen == [ship, ship]


def test_prologue_globals_are_read_once_per_roster(monkeypatch):
    """R15: `_TICK_SECONDS` (with AI_MAX_SLEEP_TICKS and _AI_BREAKDOWN) is
    read once, in the roster's prologue: A's script changing it mid-run is
    not seen by B's stamp in that run, and is from the next run on."""
    monkeypatch.setattr(ai_driver, "_TICK_SECONDS", 1 / 60)

    def bump():
        ai_driver._TICK_SECONDS = 1.0
    a, b = _rostered(monkeypatch, "A", "B", sleep=4, then={"A": bump},
                     interval=100.0)
    ai_driver.tick_all_ai(0.0)             # A's step bumps it mid-run
    assert _runs(a) == _runs(b) == 1
    assert ship_members.get(a, '_ai_next_walk_due') == pytest.approx(4 / 60)    # the cap wins
    assert ship_members.get(b, '_ai_next_walk_due') == pytest.approx(4 / 60)    # the run's read
    ai_driver.tick_all_ai(1.0)             # past both stamps: walked
    assert _runs(a) == _runs(b) == 1       # nothing due
    assert ship_members.get(a, '_ai_next_walk_due') == pytest.approx(5.0)       # 1.0 + 4 * 1.0
    assert ship_members.get(b, '_ai_next_walk_due') == pytest.approx(5.0)


def test_a_settled_roster_tick_holds_no_ship_reference(monkeypatch):
    """R11: a ship whose walk makes no bridge op is never referenced by the
    roster (`held_ships`, the roster's ship-slot fills), and the settled
    tick makes no op at all (Task 6 review o1: no `unpin` either)."""
    import sys
    ships = _rostered(monkeypatch, "A", "B")
    ai_driver.tick_all_ai(0.0)             # the due steps, the edges
    d0 = _h.aitree_bridge_counts()
    ai_driver.tick_all_ai(1 / 60)          # nothing due: settled
    d = _delta(d0)
    assert [_runs(s) for s in ships] == [1, 1]
    assert {k: v for k, v in d.items() if k not in _COUNTERS and v} == {}
    assert d["walks"] == d["bridge_free_walks"] == 2
    assert d.get("held_ships", -1) == 0
    assert d["python_calls"] == 0
    assert _h.aitree_bridge_counts()["ops_last_tick"] == 0   # Stage 11+12 B4
    n = [sys.getrefcount(s) for s in ships]
    ai_driver.tick_all_ai(2 / 60)
    assert [sys.getrefcount(s) for s in ships] == n
    d0 = _h.aitree_bridge_counts()
    ai_driver.tick_all_ai(1.0)             # both due: both walks use Python
    assert _delta(d0).get("held_ships", -1) == 2


def test_a_ship_out_of_every_set_is_held_from_its_yield(monkeypatch):
    """Task 8 review (fix round 1): B is removed from every set by A's
    script, earlier in
    the same run, and is then only cyclic garbage (ship._ai -> root -> the
    ship, as an AI's `_ship` holds it). The retired oracle's generator list
    held it, so it was walked; the native roster finds it through the weak row object table
    (Stage 7e Task 3: a C lookup, no Python, where `_registry.get` was a
    Python call that could collect) and keeps that reference from the
    yield (the held `ship` slot), so a collection at its walk's first op
    cannot take it: it is walked too, with no SystemError. Held twice in
    the run: A's slot at its script, and B from its yield."""
    from engine.appc.ships import ShipClass
    from tests.helpers.ai_rows import roster_sets
    monkeypatch.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", 0)
    made = {}

    def drop_b():
        # Out of every set (RemoveObjectFromSet keeps its AI, where
        # DeleteObjectFromSet's ET_DELETE_OBJECT_PUBLIC clears it) and out
        # of the engine's strong registries, so only its cycle holds it.
        from engine.appc import ship_lifecycle
        from engine.core import ids
        b = made["S"].GetObject("B")
        made["S"].RemoveObjectFromSet("B")
        ids.unregister(b.GetObjID())
        ship_lifecycle._live.discard(b)
    scripts = {}
    ships = []
    for name in ("A", "B"):
        s = ShipClass()
        s.SetName(name)
        leaf = PlainAI(None, name + "L")
        leaf.owner = s                         # the cycle: s._ai -> leaf -> s
        scripts[name] = leaf._script_instance = _Runs(
            then=drop_b if name == "A" else None)
        s.SetAI(leaf)
        ships.append(s)
    made.update(roster_sets(monkeypatch, [("S", ships)]))
    b_ref = weakref.ref(ships[1])
    del ships, s, leaf
    d0 = _h.aitree_bridge_counts()
    ai_driver.tick_all_ai(0.0)
    assert scripts["A"].runs == 1
    assert scripts["B"].runs == 1             # walked, as the oracle walked it
    assert _delta(d0)["held_ships"] == 2      # A's slot, B from its yield
    gc.collect()
    assert b_ref() is None                    # released when the run ended


class _LoggedRoot(ArtificialIntelligence):
    """A NotStock root that logs its own release."""

    def __init__(self, log):
        super().__init__()
        self.log = log

    def __del__(self):
        self.log.append("del root")


def test_get_ai_rebinds_the_roster_ai_after_its_call(monkeypatch):
    """Task 8 fix round 1: at an AI with no AiNode row (-2) the roster's
    `ai = ship.GetAI()` is the `get_ai` op, and the previous ship's root,
    held by the frame's `ai` slot, is released after GetAI returns
    (STORE_FAST stores, then releases), not before the call."""
    from engine.appc.ships import ShipClass
    from tests.helpers.ai_rows import roster_sets
    monkeypatch.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", 0)
    log = []
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _LoggedRoot,
                        lambda ai, t: US_DONE)
    a = ShipClass()
    a.SetName("A")
    a.SetAI(_LoggedRoot(log))
    b = ShipClass()
    b.SetName("B")
    ship_members.put(b, _ai=_Duck())                         # ai_root -2
    # The roster calls ShipClass's C GetAI (Ruling OVR-1 slice 3e) and C
    # ClearAI (slice 4g), never an instance attribute: the TEST-ONLY
    # App-call observer stands in for B's GetAI at the call, answering None
    # (no walk), and rides on A's ClearAI (the roster's US_DONE tail) to
    # let the walk state go too.

    def route(obj, name, args, body):
        if obj is b and name == "GetAI":
            return log.append("B.GetAI")
        if obj is a and name == "ClearAI":
            r = body(obj, *args)
            _h.aitree_release_walk_state()  # the walk state lets it go too
            return r
        return body(obj, *args)
    _h.method_table_set_call_observer(route)    # the conftest reset clears it
    roster_sets(monkeypatch, [("S", [a, b])])
    d0 = _h.aitree_bridge_counts()
    ai_driver.tick_all_ai(0.0)
    assert _delta(d0)["get_ai"] == 1
    assert log == ["B.GetAI", "del root"]


# ── Task 7 review o4 / o6, behaviourally (Task 8 fix round 1) ───────────────

class _OldInst:
    """A preprocessor that, at its step, installs a successor (so the
    visit's `inst` local is its last holder) and, when released, takes the
    PlainAI `victim` out of the tree (its list's last reference to it)."""

    def __init__(self, node, plist, victim):
        self.node = node
        self.plist = plist
        self.victim = victim

    def Update(self, *_a):
        succ = _Every(100.0, PreprocessingAI.PS_NORMAL)
        ai_fields.set(self.node, "_preprocessing_instance", succ)
        ai_fields.set(self.node, "_preprocess_arity_cache", (succ, "Update", 0))
        return PreprocessingAI.PS_NORMAL

    def GetNextUpdateTime(self):
        return 100.0

    def __del__(self):
        self.plist.RemoveAI(self.victim)
        self.victim = None


def test_the_unpin_op_pins_what_the_walk_holds_first():
    """o4: the release at a PreprocessingAI visit's exit (the `unpin` op,
    the visit's locals) can run a finaliser; what the walk holds unpinned
    then -- here the reached list's newest entry, a leaf walked with no op
    -- is pinned by that op's pin step BEFORE the release, as Python's
    `_reached_this_tick` list holds it. The finaliser drops the leaf's last
    other reference; the leaf stays alive for the root end, whose keep then
    holds it, as the oracle's list would."""
    leaf = PlainAI(None, "victim")
    ai_fields.set(leaf, "_script_instance", _Every(100.0, US_ACTIVE))
    ai_fields.set(leaf, "_got_focus_called", True)  # settled: its walk makes no op
    ai_fields.set(leaf, "_next_update_time", 100.0)
    plist = PriorityListAI(None, "list")
    plist.AddAI(leaf, 0)
    pre = PreprocessingAI(None, "pre")
    pre.SetContainedAI(plist)
    pre.SetPreprocessingMethod(_OldInst(pre, plist, leaf), "Update")
    ai_fields.set(pre, "_got_focus_called", True)  # no GotFocus queue holds the inst
    r = weakref.ref(leaf)
    del leaf
    tick_ai(pre, 0.0)                      # no error: the leaf was pinned
    assert ai_fields.attr(pre, "_focused_preprocessors") == [pre, r()]
    assert r() in pre.__dict__["_focused_preprocessors_keep"]
    _h.aitree_release_walk_state()
    tick_ai(pre, 1.0)                      # the leaf left the path
    gc.collect()
    assert r() is None


def _engine_frames(fn):
    """The engine Python frames `fn()` enters (sys.setprofile 'call'
    events whose code lives under engine/)."""
    import os
    import sys
    seen = []
    engine_dir = os.path.dirname(os.path.dirname(ai_driver.__file__))

    def prof(frame, event, _arg):
        if event == "call":
            f = frame.f_code.co_filename
            if f.startswith(engine_dir + os.sep):
                seen.append((os.path.basename(f), frame.f_code.co_name))

    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


def test_a_random_draw_enters_no_engine_python_frame():
    """Final review M1: the draw's `ai._current_child = child` is the node
    record's main-thread store made in C (Stage 7c Task 3, spec §7: the row,
    the name popped, the keep; the shared ref_store and the OwnedRef until
    T20 slices 20-B2 / 20-G1), so a draw runs no engine Python frame. One child, already active and
    settled, finished: the second tick's re-draw is the only arm with work
    (no activation edge, no step, no GotFocus), so the only engine frame is
    the `tick_ai` forwarder the test calls."""
    r = RandomAI(None, "random")
    a = _leaf()
    r.AddAI(a)
    tick_ai(r, 0.0)                        # the first draw; a activates
    assert ai_fields.attr(r, "_current_child") is a
    ai_fields.set(a, "_next_update_time", 100.0)  # not due at the re-draw
    ai_fields.set(a, "_status", US_DONE)  # finished: re-drawn next tick
    ai_fields.set(r, "_untried", [])  # the refill path too
    frames = _engine_frames(lambda: tick_ai(r, 1.0))
    assert (ai_fields.attr(r, "_current_child"), ai_fields.attr(a, "_status")) == (a, US_ACTIVE)   # re-drawn
    assert r.__dict__["_current_child_keep"] is a
    assert "_current_child" not in r.__dict__  # owned-guard: the owned invariant
    assert _row(r)["ain_current_child"] == handle_of(a)
    assert frames == [("ai_driver.py", "tick_ai")], frames


class _NestedFailingWalk:
    """A script whose first Update walks a second tree, inside the outer
    walk's `plain_step` op, that the core cuts short (a cycle under a fresh
    root: RecursionError), catches it (keeping no traceback) and drops the
    fresh root's last reference of its own."""

    def __init__(self):
        self.caught = None
        self.dropped = None

    def Update(self):
        if self.dropped is not None:
            return US_ACTIVE
        inner = PreprocessingAI(None, "inner")
        cyc = PreprocessingAI(None, "cycle")
        ai_fields.set(cyc, "_contained_ai", cyc)  # kept alive by its own cycle
        inner.SetContainedAI(cyc)
        self.dropped = weakref.ref(inner)
        try:
            tick_ai(inner, 0.0)
        except RecursionError as e:
            self.caught = type(e)
        ai_fields.set(cyc, "_contained_ai", None)
        del inner, cyc
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 0.0


def test_a_failed_walk_nested_in_an_op_leaves_its_pushes_pinned():
    """Final review M3: a walk nested inside an op that the core cuts short
    returns to Python-running code like a successful one, so what it left
    in the walk state (the fresh root it reached, which Python's reached
    list would hold) is pinned on the error path too. The script then drops
    its own last reference; the root stays alive for the outer root end
    (unpinned, it was freed and the root end met a dead entry: R4's
    RuntimeError), whose keep holds it until the next tick leaves it."""
    leaf = PlainAI(None, "outer")
    script = _NestedFailingWalk()
    ai_fields.set(leaf, "_script_instance", script)
    tick_ai(leaf, 0.0)
    assert script.caught is RecursionError
    assert script.dropped() is not None    # held by the walk, as Python's list
    tick_ai(leaf, 1.0)                     # not reached: the keep lets go
    _h.aitree_release_walk_state()
    gc.collect()
    assert script.dropped() is None


class _PlainCarrier(PlainAI):
    """A stock-kind (Plain) node whose class declares no `_contained_ai`."""


def test_retain_does_not_follow_a_plain_contained_attribute():
    """Final review M4, a recorded divergence (ai_walk.h THE LEAF KINDS):
    on the rows `_retain_subtree_focus` follows `_contained_ai` only where
    the node's class declares the mirrored descriptor. A plain instance
    attribute of that name on a PlainAI subclass is not followed (the
    oracle's `n.__dict__.get` would re-record `deep` too); only test types
    carry one."""
    carrier = _PlainCarrier(None, "carrier")
    ai_fields.set(carrier, "_script_instance", _Every(100.0, US_ACTIVE))
    deep = _leaf()
    carrier.__dict__["_contained_ai"] = deep  # owned-guard: a plain attribute (M4)
    ai_fields.set(carrier, "_has_focus", True)
    ai_fields.set(deep, "_has_focus", True)
    pre = PreprocessingAI(None, "pre")
    pre.SetContainedAI(carrier)
    pre.SetPreprocessingMethod(_Every(0.0, PreprocessingAI.PS_SKIP_ACTIVE),
                               "Update")
    d0 = _h.aitree_bridge_counts()
    tick_ai(pre, 0.0)
    assert _delta(d0)["retain_subtree_focus"] == 0     # on the rows
    assert ai_fields.attr(pre, "_focused_preprocessors") == [pre, carrier]
