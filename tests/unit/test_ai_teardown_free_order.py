"""The order in which ai_teardown.release_tree frees what it releases
(Ruling OVR-1 slice 4e-i; lookahead slice4-engine.md b3, decision D8).

The SDK ``__del__`` of every released instance runs at the moment its last
reference goes, so the ORDER is behaviour: the death-schedule vectors' "del"
rows and the AI walk vectors' finaliser marks record it. Pinned here on the
Python body first, so the C port is held to it by a unit test before the
vectors:

  * silence frees no instance: a wrapper found only through the handler
    predicate is silenced (SetPyWrapper(None) drops the instance it held)
    and leaves the handler list; a time-slice process it removes is held
    weakly by the manager, so it dies with the instance that keeps it;
  * release_tree: the released instances die when its ``owners`` list is
    freed at its return, last appended first, except the one still held by
    its ``inst`` local (the last instance it READ), which dies right after
    the list.

Our design: the tree is built from engine.appc.ai nodes with test
instances (tests/helpers/ai_fields), as the death-schedule recorder does;
gc is off for each release.
"""
import gc

import pytest

import App
from engine.appc import ai, ai_teardown
from engine.appc.events import TGPythonInstanceWrapper
from engine.appc.ships import ShipClass
from engine.appc.time_slice import PythonMethodProcess, g_kAIManager
from tests.helpers import ai_fields


@pytest.fixture(autouse=True)
def _clean():
    g_kAIManager.clear()
    gc.collect()
    yield
    g_kAIManager.clear()
    gc.collect()


class _Inst:
    def __init__(self, log, tag):
        self.log = log
        self.tag = tag

    def Update(self):
        return 0

    def Event(self, _evt):
        pass

    def __del__(self):
        self.log.append(self.tag)


class _Wrapper(TGPythonInstanceWrapper):
    def __del__(self):
        self.log.append(self.tag)


class _Process(PythonMethodProcess):
    def __del__(self):
        self.log.append(self.tag)


def _cond(log, tag):
    c = ai.ConditionScript()
    ai_fields.set(c, "_instance", _Inst(log, tag))
    c.SetStatus(1)
    return c


def _leaf(ship, log, tag):
    leaf = ai.PlainAI_Create(ship, tag)
    ai_fields.set(leaf, "_script_instance", _Inst(log, tag))
    return leaf


def _process(log, tag, inst):
    """A process `inst` keeps (the SDK idiom: the manager holds it weakly),
    so it dies with `inst`, after inst's own __del__."""
    p = _Process()
    p.log, p.tag = log, tag
    p.SetFunction(inst, "Update")
    g_kAIManager.Add(p)
    inst.proc = p


def _release(root, spare=None):
    was = gc.isenabled()
    gc.disable()
    try:
        ai_teardown.release_tree(root, spare)
    finally:
        if was:
            gc.enable()


def test_a_whole_tree_frees_silence_then_its_owners_last_first():
    """No spare: nodes [root, P1, C, P2]; owners [S1, I1, I2, S2]; the last
    instance read is P2's (absent) preprocessing instance, so the list frees
    last first, each instance's process after it. The predicate's wrapper
    no longer holds I1 and is off the handler list."""
    ship = ShipClass()
    log = []
    p1 = _leaf(ship, log, "S1")
    c1, c2 = _cond(log, "I1"), _cond(log, "I2")
    gate = ai.ConditionalAI_Create(ship, "C")
    gate.AddCondition(c1)
    gate.AddCondition(c2)
    gate.SetEvaluationFunction(lambda a, b: 0)
    p2 = _leaf(ship, log, "S2")
    gate.SetContainedAI(p2)
    root = ai.PriorityListAI_Create(ship, "root")
    root.AddAI(p1, 1)
    root.AddAI(gate, 2)
    # A wrapper holding I1 strongly (I1 does not keep it): found only
    # through the broadcast handler predicate; the event table is its last
    # other holder.
    w = _Wrapper()
    w.log, w.tag = log, "W"
    w.SetPyWrapper(c1._instance)
    App.g_kEventManager.AddBroadcastPythonMethodHandler(
        App.ET_OBJECT_DESTROYED, w, "Event")
    held = [w]
    del w
    _process(log, "proc1", p1._script_instance)
    _process(log, "proc2", p2._script_instance)
    assert len(g_kAIManager._live()) == 2
    assert log == []
    _release(root)
    assert log == ["S2", "proc2", "I2", "I1", "S1", "proc1"]
    assert g_kAIManager._live() == []
    w = held.pop()
    assert w.GetPyWrapper() is None
    assert all(e[0] is not w for e in
               App.g_kEventManager.GetBroadcastMethodHandlers().get(
                   App.ET_OBJECT_DESTROYED, []))


def test_a_graft_frees_the_last_read_instance_after_the_list():
    """With `spare` reaching the contained leaf, nodes == [C]: owners
    [I1, I2] and `inst` still holds I2, the last instance read, so I1 dies
    with the list and I2 after it."""
    ship = ShipClass()
    log = []
    c1, c2 = _cond(log, "I1"), _cond(log, "I2")
    gate = ai.ConditionalAI_Create(ship, "C")
    gate.AddCondition(c1)
    gate.AddCondition(c2)
    gate.SetEvaluationFunction(lambda a, b: 0)
    leaf = _leaf(ship, log, "S")
    gate.SetContainedAI(leaf)
    _release(gate, spare=leaf)
    assert log == ["I1", "I2"]
    assert leaf._script_instance is not None


def test_a_condition_watched_outside_is_read_last_and_kept():
    """The last condition's instance is read (`inst`) but watched by a
    ConditionalAI outside the release: it is not released, and the list
    frees last first."""
    ship = ShipClass()
    log = []
    c1, c2, c3 = _cond(log, "I1"), _cond(log, "I2"), _cond(log, "I3")
    gate = ai.ConditionalAI_Create(ship, "C")
    for c in (c1, c2, c3):
        gate.AddCondition(c)
    gate.SetEvaluationFunction(lambda a, b, c: 0)
    other = ai.ConditionalAI_Create(ship, "Other")
    other.AddCondition(c3)
    other.SetEvaluationFunction(lambda a: 0)
    leaf = _leaf(ship, log, "S")
    gate.SetContainedAI(leaf)
    _release(gate, spare=leaf)
    assert log == ["I2", "I1"]
    assert c3._instance is not None
