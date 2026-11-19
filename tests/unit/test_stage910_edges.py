"""Native App layer Stage 9+10 Task B1: the activation edges are native.

Spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §5.2
B-E1/E3, §5.3 (the SDK-observable order) and the A3 review's M5 ruling (a
method patched on after a verdict was cached is CALLED). The walk's
`activation()` (native/src/combat/src/ai_walk.cc) runs ConditionalAI's
condition loop itself, and each condition's SetActive / SetInactive body,
calling Python only for a hook the rows say exists (or cannot rule out).

* `_active` is written before the instance's ``Activate`` runs;
* a condition shared by two ConditionalAIs gets ``Activate`` twice;
* the loop runs over the list as it was when the loop began;
* a class patched after its verdict was decided is called on the next edge;
* a foreign condition class's own SetActive is called, and its super() call
  does not re-enter it;
* ``Activate`` raising an Exception is swallowed through
  ``dev_mode.log_swallowed``; a BaseException propagates;
* an edge on nodes and conditions with no hook makes no Python call.
"""
import pytest

import _dauntless_host as _h

from engine import dev_mode
from engine.appc import ai_driver
from engine.appc.ai import (
    ConditionScript, ConditionalAI, ConditionalAI_Create, PlainAI,
    PriorityListAI_Create, TGCondition)

US_ACTIVE = ai_driver.US_ACTIVE
US_DORMANT = ai_driver.US_DORMANT


class _Script:
    def Update(self):
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 100.0


def _leaf(name="leaf"):
    ai = PlainAI(None, name)
    ai._script_instance = _Script()
    return ai


def _always(*_statuses):
    return US_ACTIVE


def _gated(conds, name="gate", eval_fn=_always):
    node = ConditionalAI_Create(None, name)
    node.SetEvaluationFunction(eval_fn)
    for c in conds:
        node.AddCondition(c)
    node.SetContainedAI(_leaf(name + ".leaf"))
    return node


class _Recorder:
    """A condition script instance recording its hooks (and `_active` as
    each one saw it)."""

    def __init__(self, cond, log):
        self.cond = cond
        self.log = log

    def Activate(self):
        self.log.append(("Activate", self.cond.IsActive()))

    def Deactivate(self):
        self.log.append(("Deactivate", self.cond.IsActive()))


def _script_cond(log, inst_cls=_Recorder):
    cond = ConditionScript()
    cond._instance = inst_cls(cond, log)
    return cond


def _flip(gate_on):
    """A root picking `gate` while gate_on[0], else a fallback leaf."""

    def Gate(*_statuses):
        return US_ACTIVE if gate_on[0] else US_DORMANT
    return Gate


def test_active_is_written_before_activate_and_cleared_before_deactivate():
    log = []
    cond = _script_cond(log)
    on = [True]
    root = PriorityListAI_Create(None, "root")
    root.AddAI(_gated([cond], eval_fn=_flip(on)), 0)
    root.AddAI(_leaf("fallback"), 1)
    ai_driver.tick_ai(root, 0.0)
    assert log == [("Activate", 1)]
    on[0] = False
    ai_driver.tick_ai(root, 1.0)
    assert log == [("Activate", 1), ("Deactivate", 0)]


def test_a_shared_condition_gets_activate_twice():
    log = []
    cond = _script_cond(log)
    root = PriorityListAI_Create(None, "root")
    # A sequence-free shape reaching both: the priority list's chosen gate
    # contains the second gate.
    inner = _gated([cond], "inner")
    outer = ConditionalAI_Create(None, "outer")
    outer.SetEvaluationFunction(_always)
    outer.AddCondition(cond)
    outer.SetContainedAI(inner)
    root.AddAI(outer, 0)
    ai_driver.tick_ai(root, 0.0)
    assert log == [("Activate", 1), ("Activate", 1)]


def test_the_condition_loop_runs_over_the_list_it_began_with():
    """An Activate that adds a condition to its own node: the loop is not
    extended (Python iterated the tuple it read). AddCondition on the
    already-active node activates the late one itself, once."""
    log = []
    late_log = []
    late = _script_cond(late_log)
    holder = {}

    class AddsOne(_Recorder):
        def Activate(self):
            super().Activate()
            if late not in holder["gate"].GetConditions():
                holder["gate"].AddCondition(late)

    first = _script_cond(log, AddsOne)
    gate = _gated([first])
    holder["gate"] = gate
    ai_driver.tick_ai(gate, 0.0)
    assert log == [("Activate", 1)]
    assert late_log == [("Activate", 1)]   # AddCondition's own, not the loop's


def test_an_activate_patched_on_after_construction_is_called():
    """A3 review M5: the instance class had no Activate when its row's flag
    was decided; a patch on the class afterwards is called on the next
    edge."""
    calls = []

    class Bare:
        def __init__(self, cond, log):
            pass

    cond = _script_cond(calls, Bare)
    on = [True]
    root = PriorityListAI_Create(None, "root")
    root.AddAI(_gated([cond], eval_fn=_flip(on)), 0)
    root.AddAI(_leaf("fallback"), 1)
    ai_driver.tick_ai(root, 0.0)
    assert calls == []
    Bare.Activate = lambda self: calls.append("patched")
    on[0] = False
    ai_driver.tick_ai(root, 1.0)
    on[0] = True
    ai_driver.tick_ai(root, 2.0)
    assert calls == ["patched"]


def test_a_stock_hook_patched_on_after_construction_is_called(monkeypatch):
    """A3 review M5 for the class verdicts: TGCondition.SetActive and
    ConditionalAI._on_activated patched after the tree was built are each
    called on the next edge."""
    seen = []
    cond = TGCondition()
    on = [True]
    root = PriorityListAI_Create(None, "root")
    gate = _gated([cond], eval_fn=_flip(on))
    root.AddAI(gate, 0)
    root.AddAI(_leaf("fallback"), 1)
    ai_driver.tick_ai(root, 0.0)
    assert cond.IsActive() == 1
    stock_set_inactive = TGCondition.SetInactive

    def set_inactive(self, *args):
        seen.append(("SetInactive", self))
        stock_set_inactive(self, *args)
    monkeypatch.setattr(TGCondition, "SetInactive", set_inactive)
    on[0] = False
    ai_driver.tick_ai(root, 1.0)
    assert seen == [("SetInactive", cond)]
    assert cond.IsActive() == 0

    stock_on_activated = ConditionalAI._on_activated

    def on_activated(self):
        seen.append(("_on_activated", self))
        stock_on_activated(self)
    monkeypatch.setattr(ConditionalAI, "_on_activated", on_activated)
    on[0] = True
    ai_driver.tick_ai(root, 2.0)
    assert seen[1:] == [("_on_activated", gate)]
    assert cond.IsActive() == 1


def test_a_foreign_set_active_is_called_and_its_super_does_not_reenter():
    calls = []

    class Own(ConditionScript):
        def SetActive(self, *args):
            calls.append("own")
            super().SetActive(*args)

    log = []
    cond = Own()
    cond._instance = _Recorder(cond, log)
    gate = _gated([cond])
    ai_driver.tick_ai(gate, 0.0)
    assert calls == ["own"]
    assert log == [("Activate", 1)]


def test_an_activate_exception_is_swallowed_and_a_base_exception_propagates(
        monkeypatch):
    swallowed = []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda what, exc: swallowed.append((what, type(exc))))

    class Raises:
        def __init__(self, cond, log):
            pass

        def Activate(self):
            raise ValueError("boom")

    cond = _script_cond([], Raises)
    cond.SetActive()
    assert swallowed == [("condition Activate", ValueError)]
    assert cond.IsActive() == 1

    class Stop(BaseException):
        pass

    class Halts(Raises):
        def Activate(self):
            raise Stop()

    cond2 = _script_cond([], Halts)
    with pytest.raises(Stop):
        cond2.SetActive()
    assert cond2.IsActive() == 1   # `_active` was written first


def test_an_edge_with_no_hook_makes_no_python_call():
    """The exit statement (§5.2): edges on nodes and conditions whose
    instances define no hook make no CPython call."""

    class NoHooks:
        def __init__(self, cond, log):
            pass

    conds = [TGCondition(), _script_cond([], NoHooks)]
    on = [True]
    root = PriorityListAI_Create(None, "root")
    root.AddAI(_gated(conds, eval_fn=_flip(on)), 0)
    root.AddAI(_leaf("fallback"), 1)
    for t in range(3):   # warm: every leaf's first visit is done
        ai_driver.tick_ai(root, float(t))
    # The walk below makes Python calls of its own (the gate's EvalFunc,
    # the fallback's first visit): the edges' ops are what must not move.
    before = _h.aitree_bridge_counts()
    on[0] = False
    ai_driver.tick_ai(root, 3.0)
    after = _h.aitree_bridge_counts()
    for op in ("activation_hook", "condition_activate", "condition_hook",
               "refresh_verdict"):
        assert after[op] == before[op], op
    assert all(c.IsActive() == 0 for c in conds)


def test_a_rowless_condition_is_refused():
    with pytest.raises(TypeError, match="no Condition row"):
        _h.condition_set_active(object(), True)


def test_is_active_is_a_c_getter():
    assert type(TGCondition.__dict__["IsActive"]).__name__ == "method_descriptor"
    cond = TGCondition()
    assert cond.IsActive() == 0
    cond.SetActive()
    assert cond.IsActive() == 1 and cond._active is True
    cond.SetInactive()
    assert cond.IsActive() == 0


def test_a_patched_stock_hook_reaches_the_next_rows_plan(monkeypatch):
    """A3 review M5: the stock hooks are the ones frozen at import, so a
    STOCK class patched afterwards reads as a class with hooks of its own
    (2); once an edge has found the change, the row plans are rebuilt and a
    node built after it carries the new verdict from its first row write."""
    from engine.appc import native_combat as nc
    gate = _gated([TGCondition()])
    assert _h.combat_get_scalar(gate._nslot, nc._fid("ain_hook"),
                                nc._push_code("PUSH_INT")) == 1
    monkeypatch.setattr(ConditionalAI, "_on_activated",
                        lambda self: None)
    assert nc._ai_hook(ConditionalAI) == 2
    ai_driver.tick_ai(gate, 0.0)      # the edge finds it, the plans go
    fresh = ConditionalAI_Create(None, "fresh")
    assert _h.combat_get_scalar(fresh._nslot, nc._fid("ain_hook"),
                                nc._push_code("PUSH_INT")) == 2


# ── B1 review I-1: ConditionScript's super() target is called when it is not
#    TGCondition's own ─────────────────────────────────────────────────────────

def test_a_patched_tgcondition_set_active_is_called_for_a_condition_script(
        monkeypatch):
    from engine.appc.ai import TGCondition as TG
    log = []
    stock_on, stock_off = TG.SetActive, TG.SetInactive

    def on(self, *args):
        log.append(("TG.SetActive", self))
        stock_on(self, *args)

    def off(self, *args):
        log.append(("TG.SetInactive", self))
        stock_off(self, *args)
    cond = _script_cond(log)
    gate_on = [True]
    root = PriorityListAI_Create(None, "root")
    root.AddAI(_gated([cond], eval_fn=_flip(gate_on)), 0)
    root.AddAI(_leaf("fallback"), 1)
    monkeypatch.setattr(TG, "SetActive", on)
    monkeypatch.setattr(TG, "SetInactive", off)
    ai_driver.tick_ai(root, 0.0)
    assert log == [("TG.SetActive", cond), ("Activate", 1)]
    gate_on[0] = False
    ai_driver.tick_ai(root, 1.0)
    assert log[2:] == [("TG.SetInactive", cond), ("Deactivate", 0)]
    # a direct Python call takes the same path
    cond.SetActive()
    assert log[4:] == [("TG.SetActive", cond), ("Activate", 1)]


def test_a_mixin_between_condition_script_and_tgcondition_is_called():
    log = []

    class Mixin(TGCondition):
        def SetActive(self, *args):
            log.append("Mixin.SetActive")
            super().SetActive(*args)

    class Mixed(ConditionScript, Mixin):
        pass

    assert [k.__name__ for k in Mixed.__mro__[:4]] == [
        "Mixed", "ConditionScript", "Mixin", "TGCondition"]
    cond = Mixed()
    cond._instance = _Recorder(cond, log)
    ai_driver.tick_ai(_gated([cond]), 0.0)
    assert log == ["Mixin.SetActive", ("Activate", 1)]


# ── B1 review M-1: an instance-dict hook is called ───────────────────────────

def test_an_instance_dict_node_hook_is_called():
    seen = []
    gate = _gated([TGCondition()])
    gate._on_activated = lambda: seen.append("own _on_activated")
    leaf = _leaf("plain")
    leaf._on_activated = lambda: seen.append("leaf _on_activated")
    root = PriorityListAI_Create(None, "root")
    root.AddAI(gate, 0)
    gate.SetContainedAI(leaf)
    ai_driver.tick_ai(root, 0.0)
    assert sorted(seen) == ["leaf _on_activated", "own _on_activated"]
    assert gate.GetConditions()[0].IsActive() == 0   # its override ran instead


def test_an_instance_dict_condition_set_active_is_called():
    seen = []
    cond = TGCondition()
    cond.SetActive = lambda *a: seen.append("own SetActive")
    script = _script_cond([])
    script.SetActive = lambda *a: seen.append("own script SetActive")
    ai_driver.tick_ai(_gated([cond, script]), 0.0)
    assert seen == ["own SetActive", "own script SetActive"]
    assert cond.IsActive() == 0 and script.IsActive() == 0


def test_an_instance_dict_activate_is_called():
    seen = []

    class Bare:
        def __init__(self, cond, log):
            pass

    cond = _script_cond([], Bare)
    cond._instance.Activate = lambda: seen.append(("Activate", cond.IsActive()))
    ai_driver.tick_ai(_gated([cond]), 0.0)
    assert seen == [("Activate", 1)]


# ── B1 review M-3: off the main thread the owned write is queued ─────────────

def test_off_the_main_thread_the_active_write_takes_the_descriptor_queue(
        monkeypatch):
    import threading
    from engine.appc import native_combat as nc
    log = []
    cond = _script_cond(log)
    fid = nc._fid("cond_active")
    code = nc._push_code("PUSH_INT")
    monkeypatch.setattr(nc, "_MAIN_IDENT", threading.get_ident() + 1)
    cond.SetActive()
    # the instance hook ran; the row write waits in the descriptor's queue
    assert log == [("Activate", 1)]
    assert _h.combat_get_scalar(cond._nslot, fid, code) == 0
    monkeypatch.undo()
    nc.drain()
    assert _h.combat_get_scalar(cond._nslot, fid, code) == 1
    assert cond.IsActive() == 1


# ── B1 review M-2: the root end's order with native edges ───────────────────

class _FocusScript:
    def __init__(self, name, log):
        self.name = name
        self.log = log

    def Update(self):
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 100.0

    def GotFocus(self):
        self.log.append(("GotFocus", self.name))

    def LostFocus(self):
        self.log.append(("LostFocus", self.name))


class _NamedRecorder:
    def __init__(self, name, log):
        self.name = name
        self.log = log

    def Activate(self):
        self.log.append(("Activate", self.name))

    def Deactivate(self):
        self.log.append(("Deactivate", self.name))


def test_a_handover_runs_departures_before_arrivals_after_the_flush():
    """LostFocus of the leaving leaf, then the GotFocus flush of the
    arriving one, then the leaving gate's condition Deactivate, then the
    arriving gate's Activate (spec §5.3)."""
    log = []
    conds = {}
    gates = []
    for name in ("A", "B"):
        c = ConditionScript()
        c._instance = _NamedRecorder(name, log)
        c.SetStatus(1)
        conds[name] = c
        leaf = PlainAI(None, name + "leaf")
        leaf._script_instance = _FocusScript(name + "leaf", log)
        gate = ConditionalAI_Create(None, name)
        gate.SetEvaluationFunction(
            lambda s, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT:
            ACTIVE if s else DORMANT)
        gate.AddCondition(c)
        gate.SetContainedAI(leaf)
        gates.append(gate)
    root = PriorityListAI_Create(None, "root")
    root.AddAI(gates[0], 0)
    root.AddAI(gates[1], 1)
    ai_driver.tick_ai(root, 0.0)
    assert ("Activate", "A") in log and conds["A"].IsActive() == 1
    del log[:]
    conds["A"].SetStatus(0)
    ai_driver.tick_ai(root, 1.0)
    assert log == [("LostFocus", "Aleaf"), ("GotFocus", "Bleaf"),
                   ("Deactivate", "A"), ("Activate", "B")], log
    assert conds["A"].IsActive() == 0 and conds["B"].IsActive() == 1


def test_a_finaliser_dropped_mid_walk_runs_before_the_root_end_deactivates():
    """A condition dropped with its node mid-walk is finalised before the
    root end deactivates the departing gate's condition (the vector's
    finaliser scene, with a logging instance in place of the recorder)."""
    import weakref
    log = []

    class Dropped(TGCondition):
        def __del__(self):
            log.append("del")

    dropped = Dropped()
    dropped.SetStatus(1)
    gated = ConditionalAI(None, "Gated")
    gated.AddCondition(dropped)
    gated.SetEvaluationFunction(lambda a: US_ACTIVE if a else US_DORMANT)
    gated.SetContainedAI(_leaf("GatedLeaf"))
    del dropped
    gone = weakref.ref(gated)
    other_cond = ConditionScript()
    other_cond._instance = _NamedRecorder("Other", log)
    other_cond.SetStatus(1)
    other = ConditionalAI_Create(None, "Other")
    other.SetEvaluationFunction(lambda a: US_ACTIVE if a else US_DORMANT)
    other.AddCondition(other_cond)
    other.SetContainedAI(_leaf("OtherLeaf"))
    holder = {}

    class Remover:
        def Update(self):
            if gone() is not None:
                holder["root"].RemoveAI(gone())
                log.append("removed")
            return US_ACTIVE

        def GetNextUpdateTime(self):
            return 0.0

    remover = PlainAI(None, "Remover")
    remover._script_instance = Remover()
    root = PriorityListAI_Create(None, "Root")
    root.AddAI(other, 0)
    root.AddAI(remover, 1)
    root.AddAI(gated, 2)
    holder["root"] = root
    del gated
    ai_driver.tick_ai(root, 0.0)
    assert log == [("Activate", "Other")]
    other_cond.SetStatus(0)          # the Remover takes the path
    ai_driver.tick_ai(root, 1.0)
    assert log[1:] == ["removed", "del", ("Deactivate", "Other")], log
    assert other_cond.IsActive() == 0
