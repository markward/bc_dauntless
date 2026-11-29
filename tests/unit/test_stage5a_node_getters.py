"""Stage 5a Task 2: the AI node getters are C method descriptors, and the
native AI walk reads ``_interruptable`` and ``_script_instance`` itself.

Spec docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md
§2.2 and R4. ``ArtificialIntelligence.IsInterruptable`` / ``HasFocus`` /
``IsPaused`` are fixed-function C getters (native/src/host/methods/ai.def,
``_dauntless_host.install_fixed_getter``), each exactly its deleted body
``1 if self.<attr> else 0`` (frozen in tests/helpers/oracle_app_getters.py,
``NODE_GETTERS``, until hygiene slice 2.11; its outcomes recorded in
tests/fixtures/getter_vectors.json.gz, tests/helpers/answer_stream.py); no
override check (the Appc contract). ``IsActive`` is C too.

The walk: a PreprocessingAI's non-interruptable bypass reads the contained
node's ``_interruptable`` from its row (mirrored, Stage 5c Task 3; the walk
core native/src/combat/src/ai_walk.cc since Task 6) instead of calling
``IsInterruptable()``; a contained object with no AiNode row raises
TypeError naming its type (Stage 5c plan P7, which retired 5a's type-test
arm, 5a plan ruling P2); a PlainAI step (aitree.cc's plain_step op) reads
``ai._script_instance`` and calls ``GetScriptInstance()`` only when that is
None.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import operator

import pytest

import _dauntless_host as _h

import App
from engine.appc import ai_driver
from engine.appc import c_getters
from engine.appc.ai import (
    ArtificialIntelligence, PlainAI, PlainAI_Create, PreprocessingAI,
    PreprocessingAI_Create)
from tests.helpers import answer_stream as ans
from tests.unit.test_stage4a_getter_differential import (
    _definer, _engine_classes, _import_engine)
from tests.helpers import ai_fields

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_stage5a_node_getters.py::test_each_is_the_recorded_answer":
        "test_stage5a_node_getters.py::test_each_matches_the_frozen_body",
})

_PAIRS = [("IsInterruptable", "_interruptable"), ("HasFocus", "_has_focus"),
          ("IsPaused", "_paused")]
_US_ACTIVE = ArtificialIntelligence.US_ACTIVE
# Owned by the node's mirror row since native App layer Stage 5c Task 2 (the
# row is the only copy: written and read as an attribute, never through
# __dict__; plan P9). Mirrored into it since Stage 5c Task 3
# (`_interruptable`: the __dict__ stays the truth, but every write goes
# through the descriptor, which pushes its truth). `_paused` stays a plain
# attribute.
_OWNED = {"_has_focus"}
_MIRRORED = {"_interruptable"}


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen bodies' recorded outcomes, one stream per test."""
    yield from ans.stream(request, "getter", "getter")


def _write(node, attr, value):
    """`value` stored as the getter's body will read it: the attribute for
    an owned or mirrored field (into the row), the instance dict
    otherwise."""
    if attr in _OWNED or attr in _MIRRORED:
        setattr(node, attr, value)
    else:
        node.__dict__[attr] = value


def _node():
    return ArtificialIntelligence(None, "n")


def _outcome(call, obj):
    try:
        v = call(obj)
        return ("value", type(v), v)
    except Exception as e:  # noqa: BLE001 - compared, not swallowed
        return ("raise", type(e), str(e), getattr(e, "name", None),
                getattr(e, "obj", None) is obj, type(e.__cause__),
                type(e.__context__))


def _assert_same(obj, method):
    py = ans.want(method)
    for how, call in (("method", operator.methodcaller(method)),
                      ("bound", lambda o: getattr(o, method)()),
                      ("unbound",
                       lambda o: getattr(ArtificialIntelligence, method)(o))):
        got = _outcome(call, obj)
        assert ans.canon(got) == py, (method, how, got, py)
    return py


# ── the table ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,attr", _PAIRS)
def test_each_is_a_fixed_c_descriptor_and_its_body_is_gone(method, attr):
    rows = {(q, m): reads for q, m, reads, _doc in c_getters.table()}
    gid = "ArtificialIntelligence." + method
    assert rows.get(("ArtificialIntelligence", method)) == "fixed:" + gid
    d = ArtificialIntelligence.__dict__[method]
    assert type(d).__name__ == "method_descriptor", d
    assert _h.method_getter_target(d) == (ArtificialIntelligence, method,
                                          "fixed:" + gid)
    assert (ArtificialIntelligence, method, "fixed:" + gid) in \
        c_getters.INSTALLED
    assert d.__doc__


def test_is_active_is_a_c_method_too():
    """IsActive is C since C runtime phase 2 Task 17 (methods/ai.def)."""
    assert type(ArtificialIntelligence.__dict__["IsActive"]).__name__ == \
        "method_descriptor"


def test_every_engine_node_class_inherits_the_descriptors():
    _import_engine()
    for method, _attr in _PAIRS:
        installed = ArtificialIntelligence.__dict__[method]
        for cls in _engine_classes(ArtificialIntelligence):
            assert _definer(cls, method) is ArtificialIntelligence, (cls, method)
            assert getattr(cls, method) is installed


# ── the differential against the frozen bodies ──────────────────────────────

class _Truth:
    def __init__(self, t):
        self.t = t

    def __bool__(self):
        return self.t


@pytest.mark.parametrize("method,attr", _PAIRS)
@pytest.mark.parametrize("value", [True, False, 0, 1, 2, "", "x", None, 0.0,
                                   float("nan"), [], [0], _Truth(True),
                                   _Truth(False)])
def test_each_is_the_recorded_answer(method, attr, value):
    node = _node()
    _write(node, attr, value)
    got = getattr(node, method)()
    assert type(got) is int
    _assert_same(node, method)


class _BadBool:
    def __bool__(self):
        raise ZeroDivisionError("bad truth")


@pytest.mark.parametrize("method,attr", _PAIRS)
def test_a_subclass_override_wins(method, attr):
    class Sub(ArtificialIntelligence):
        pass
    setattr(Sub, method, lambda self: 7)
    assert getattr(Sub(None, "s"), method)() == 7
    node = _node()
    setattr(node, method, lambda: 8)          # an instance shadow, too
    assert getattr(node, method)() == 8


def test_the_setters_round_trip():
    node = _node()
    assert (node.IsInterruptable(), node.HasFocus(), node.IsPaused()) == \
        (1, 0, 0)
    node.SetInterruptable(0)
    node.Pause()
    ai_fields.set(node, "_has_focus", True)
    assert (node.IsInterruptable(), node.HasFocus(), node.IsPaused()) == \
        (0, 1, 1)
    node.Unpause()
    assert node.IsPaused() == 0


# ── the walk reads `_interruptable` ─────────────────────────────────────────

class _Child:
    def __init__(self):
        self.updates = 0

    def GetNextUpdateTime(self):
        return 0.0

    def Update(self):
        self.updates += 1
        return _US_ACTIVE


class _Blocker:
    """A preprocessor that would suppress the child (PS_SKIP_ACTIVE)."""
    def __init__(self):
        self.updates = 0

    def Update(self, dEndTime):
        self.updates += 1
        return App.PreprocessingAI.PS_SKIP_ACTIVE


def _preprocessed(interruptable):
    node = PreprocessingAI_Create(None, "wrap")
    child_ai = PlainAI_Create(None, "child")
    child = _Child()
    ai_fields.set(child_ai, "_script_instance", child)
    child_ai.SetInterruptable(interruptable)
    node.SetContainedAI(child_ai)
    pre = _Blocker()
    node.SetPreprocessingMethod(pre, "Update")
    return node, pre, child, child_ai


def _raise(*_a, **_k):
    raise AssertionError("the walk called IsInterruptable")


def test_the_walk_reads_interruptable_without_the_method(monkeypatch):
    monkeypatch.setattr(ArtificialIntelligence, "IsInterruptable", _raise)
    # An active, non-interruptable contained node still bypasses...
    node, pre, child, child_ai = _preprocessed(0)
    ai_driver.tick_ai(node, 0.0)
    assert (child.updates, pre.updates) == (1, 0)
    # ... an interruptable one does not ...
    node, pre, child, child_ai = _preprocessed(1)
    ai_driver.tick_ai(node, 0.0)
    assert (child.updates, pre.updates) == (0, 1)
    # ... and the flag's truth is Python's, read at each walk.
    node, pre, child, child_ai = _preprocessed(1)
    ai_fields.set(child_ai, "_interruptable", _Truth(False))
    ai_driver.tick_ai(node, 0.0)
    assert (child.updates, pre.updates) == (1, 0)
    ai_fields.set(child_ai, "_interruptable", "x")
    ai_driver.tick_ai(node, 1.0)
    assert (child.updates, pre.updates) == (1, 1)


def test_an_instance_override_of_is_interruptable_is_not_seen():
    """The Appc contract (5a plan ruling P2): the walk never asks the method."""
    node, pre, child, child_ai = _preprocessed(1)
    child_ai.IsInterruptable = lambda: 0
    ai_driver.tick_ai(node, 0.0)
    assert (child.updates, pre.updates) == (0, 1)


def test_a_raising_interruptable_truth_test_raises_at_the_write():
    """`_interruptable` is owned as a bool (OwnedScalar(bool), Stage 7c
    Task 3; mirrored as its truth since 5c Task 3): a value whose truth test
    raises raises at the assignment and is not stored, so the walk reads
    the value the node had."""
    node, pre, child, child_ai = _preprocessed(1)
    with pytest.raises(ZeroDivisionError, match="bad truth"):
        ai_fields.set(child_ai, "_interruptable", _BadBool())
    assert ai_fields.attr(child_ai, "_interruptable") is True
    assert "_interruptable" not in child_ai.__dict__  # owned-guard: the owned invariant
    ai_driver.tick_ai(node, 0.0)
    assert (child.updates, pre.updates) == (0, 1)


def test_deleting_interruptable_is_refused():
    """`_interruptable` is owned (Stage 7c Task 3; mirrored since 5c Task
    3): its descriptor has no __delete__, so it can never go missing, and
    the row keeps its value."""
    node, pre, child, child_ai = _preprocessed(0)
    with pytest.raises(AttributeError):
        del child_ai._interruptable
    assert ai_fields.attr(child_ai, "_interruptable") is False
    row = _h.combat_dump(handle_of(child_ai))
    assert row["ain_interruptable"] == 0
    ai_driver.tick_ai(node, 0.0)
    assert (child.updates, pre.updates) == (1, 0)


class _Foreign:
    """A contained object that is not an ArtificialIntelligence (a test
    double, the 5a duck type): it has no AiNode row. Its IsInterruptable
    counts the asks."""
    def __init__(self, interruptable):
        ai_fields.set(self, "_status", _US_ACTIVE)
        ai_fields.set(self, "_has_focus", False)
        self.asked = 0
        self._interruptable_answer = interruptable

    def IsInterruptable(self):
        self.asked += 1
        return self._interruptable_answer


@pytest.mark.parametrize("bound", [False, True], ids=["bare", "bypass"])
def test_a_rowless_contained_object_raises_type_error(bound):
    """Stage 5c Task 6 (plan P7, spec R3; replaces 5a's foreign-contained
    test, PF1): the walk reads the contained node's status and
    interruptable flag from its row, so a contained object with no row
    raises TypeError naming its type where the walk reaches it -- the bare
    node's walk of it, or the bypass test -- and its IsInterruptable is
    never asked."""
    pre = PreprocessingAI()
    if bound:
        blocker = _Blocker()
        pre.SetPreprocessingMethod(blocker, "Update")
    foreign = _Foreign(1)
    ai_fields.set(pre, "_contained_ai", foreign)
    with pytest.raises(TypeError, match="_Foreign"):
        ai_driver.tick_ai(pre, 0.0)
    assert foreign.asked == 0
    if bound:
        assert blocker.updates == 0


# ── the walk reads `_script_instance` ───────────────────────────────────────

def _counting(calls, child):
    def GetScriptInstance(self):
        calls["n"] += 1
        if self._script_instance is None:
            ai_fields.set(self, "_script_instance", child)
        return self._script_instance
    return GetScriptInstance


def test_the_walk_reads_the_script_instance_without_the_method(monkeypatch):
    calls = {"n": 0}
    child = _Child()
    monkeypatch.setattr(PlainAI, "GetScriptInstance", _counting(calls, child))
    # An instance already set: the method is never called.
    ai = PlainAI_Create(None, "set")
    ai_fields.set(ai, "_script_instance", child)
    for i in range(5):
        ai_driver.tick_ai(ai, float(i))
    assert (calls["n"], child.updates) == (0, 5)
    # None: asked once (it builds the instance), then never again -- the
    # C GetScriptInstance (checkpoint A sweep A8c-4, M13: the walk calls the
    # C function, so the class patch is not entered; the App-call observer
    # sees the call).
    seen = []

    def observe(obj, name, args, body):
        if name == "GetScriptInstance":
            seen.append(obj)
        return body(obj, *args)
    ai = PlainAI_Create(None, "lazy")
    assert ai._script_instance is None
    _h.method_table_set_call_observer(observe)
    try:
        for i in range(5):
            ai_driver.tick_ai(ai, float(i))
    finally:
        _h.method_table_set_call_observer(None)
    assert calls["n"] == 0 and seen == [ai]
    assert ai._script_instance is not None      # the stock lazy instance


def test_a_falsy_script_instance_is_used_as_it_is(monkeypatch):
    """Only None asks the method (an identity test, not a truth test)."""
    calls = {"n": 0}

    class Falsy(_Child):
        def __bool__(self):
            return False
    child = Falsy()
    monkeypatch.setattr(PlainAI, "GetScriptInstance",
                        _counting(calls, _Child()))
    ai = PlainAI_Create(None, "falsy")
    ai_fields.set(ai, "_script_instance", child)
    ai_driver.tick_ai(ai, 0.0)
    assert (calls["n"], child.updates) == (0, 1)


def test_the_stock_lazy_instance_is_still_built():
    ai = PlainAI_Create(None, "stock")
    assert ai._script_instance is None
    ai_driver.tick_ai(ai, 0.0)
    assert ai._script_instance is not None
    assert type(ai._script_instance).__name__ == "_AIScriptInstance"
