"""Native App layer Stage 9+10 Task B1: the activation edges are native.

Spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §5.2
B-E1/E3, §5.3 (the SDK-observable order), the A3 review's M5 ruling for SDK
objects (a condition instance's Activate patched on after its flag was
cached is CALLED) and Ruling OVR-1 (Mark's option A, 2026-11-22: native code
calls the C function; a node's or a condition's own hook, a patch of it or
an instance attribute reaches Python callers only). The walk's
`activation()` (native/src/combat/src/ai_walk.cc) runs ConditionalAI's
condition loop itself, and each condition's SetActive / SetInactive C body,
calling Python only for an SDK instance hook the rows say exists (or cannot
rule out).

* `_active` is written before the instance's ``Activate`` runs;
* a condition shared by two ConditionalAIs gets ``Activate`` twice;
* the loop runs over the list as it was when the loop began;
* an SDK instance class patched after its flag was decided is called on the
  next edge;
* a node's or a condition's own hook (a subclass's, a patch, an instance
  attribute) is never called by the walk; a Python caller still reaches it;
* ``Activate`` raising an Exception is swallowed through
  ``dev_mode.log_swallowed``; a BaseException propagates;
* an edge on nodes and conditions with no hook makes no Python call.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
from tests.helpers import swallow_observer
import pytest

import _dauntless_host as _h

from engine import dev_mode
from engine.appc import ai_driver
from engine.appc.ai import (
    ConditionScript, ConditionalAI, ConditionalAI_Create, PlainAI,
    PriorityListAI_Create, TGCondition)
from tests.helpers import ai_fields

US_ACTIVE = ai_driver.US_ACTIVE
US_DORMANT = ai_driver.US_DORMANT


class _Script:
    def Update(self):
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 100.0


def _leaf(name="leaf"):
    ai = PlainAI(None, name)
    ai_fields.set(ai, "_script_instance", _Script())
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
    ai_fields.set(cond, "_instance", inst_cls(cond, log))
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


def test_a_stock_hook_patched_on_after_construction_is_not_called_by_the_walk(
        monkeypatch):
    """Ruling OVR-1 (was A3 review M5 for the class verdicts):
    TGCondition.SetInactive and ConditionalAI._on_activated patched after
    the tree was built are never called by the walk (its C bodies run); a
    Python caller still reaches each patch."""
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
    assert seen == []
    assert cond.IsActive() == 0

    stock_on_activated = ConditionalAI._on_activated

    def on_activated(self):
        seen.append(("_on_activated", self))
        stock_on_activated(self)
    monkeypatch.setattr(ConditionalAI, "_on_activated", on_activated)
    on[0] = True
    ai_driver.tick_ai(root, 2.0)
    assert seen == []
    assert cond.IsActive() == 1
    # Python callers see both patches.
    cond.SetInactive()
    gate._on_activated()
    assert seen == [("SetInactive", cond), ("_on_activated", gate)]
    assert cond.IsActive() == 1   # the patched hook ran the stock loop


def test_a_foreign_set_active_is_not_called_by_the_walk():
    """Ruling OVR-1: a ConditionScript subclass's own SetActive is never
    called by the walk (ConditionScript's C body runs: `_active`, then the
    instance's Activate); a Python caller reaches it, and its super() call
    runs the C body without re-entering it."""
    calls = []

    class Own(ConditionScript):
        def SetActive(self, *args):
            calls.append("own")
            super().SetActive(*args)

    log = []
    cond = Own()
    ai_fields.set(cond, "_instance", _Recorder(cond, log))
    gate = _gated([cond])
    ai_driver.tick_ai(gate, 0.0)
    assert calls == []
    assert log == [("Activate", 1)]
    cond.SetActive()
    assert calls == ["own"]
    assert log == [("Activate", 1), ("Activate", 1)]


def test_an_activate_exception_is_swallowed_and_a_base_exception_propagates(
        monkeypatch):
    swallowed = []
    swallow_observer.intercept(monkeypatch,
                               lambda what, exc: swallowed.append((what, type(exc))))
    # Option A (Ruling OVR-1 slice 4f): the native log is the C one, never a
    # patch of the Python name.
    patched = []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda *a, **k: patched.append(a))

    class Raises:
        def __init__(self, cond, log):
            pass

        def Activate(self):
            raise ValueError("boom")

    cond = _script_cond([], Raises)
    cond.SetActive()
    assert swallowed == [("condition Activate", ValueError)]
    assert patched == []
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
    for op in ("condition_hook", "focus_hook"):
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
    assert cond.IsActive() == 1 and ai_fields.get(cond, "_active") is True
    cond.SetInactive()
    assert cond.IsActive() == 0


def test_a_patched_stock_hook_never_reaches_a_rows_hook(monkeypatch):
    """Ruling OVR-1 (was A3 review M5): a record's hook is its kind's
    (ConditionalAI's 1), decided at its C __init__ and never again: a STOCK
    class patched afterwards changes no record, old or new, and the walk
    never calls the patch."""
    from engine.appc import native_combat as nc
    gate = _gated([TGCondition()])
    assert _h.combat_get_scalar(handle_of(gate), nc._fid("ain_hook"),
                                nc._push_code("PUSH_INT")) == 1
    called = []
    monkeypatch.setattr(ConditionalAI, "_on_activated",
                        lambda self: called.append(self))
    fresh = ConditionalAI_Create(None, "fresh")
    assert _h.combat_get_scalar(handle_of(fresh), nc._fid("ain_hook"),
                                nc._push_code("PUSH_INT")) == 1
    ai_driver.tick_ai(gate, 0.0)
    assert called == []
    assert gate.GetConditions()[0].IsActive() == 1
    assert _h.combat_get_scalar(handle_of(gate), nc._fid("ain_hook"),
                                nc._push_code("PUSH_INT")) == 1


# ── B1 review I-1, re-anchored on Ruling OVR-1: ConditionScript's super()
#    target is TGCondition's C body, whatever the MRO holds ─────────────────

def test_a_patched_tgcondition_set_active_is_never_called_for_a_condition_script(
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
    assert log == [("Activate", 1)]
    gate_on[0] = False
    ai_driver.tick_ai(root, 1.0)
    assert log[1:] == [("Deactivate", 0)]
    # a Python call of ConditionScript's C SetActive takes the same path
    cond.SetActive()
    assert log[2:] == [("Activate", 1)]
    # a Python caller of the patched name reaches the patch
    TG.SetActive(cond)
    assert log[3:] == [("TG.SetActive", cond)]


def test_a_mixin_between_condition_script_and_tgcondition_is_not_called():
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
    ai_fields.set(cond, "_instance", _Recorder(cond, log))
    ai_driver.tick_ai(_gated([cond]), 0.0)
    assert log == [("Activate", 1)]
    Mixin.SetActive(cond)
    assert log[1:] == ["Mixin.SetActive"]


# ── B1 review M-1, re-anchored on Ruling OVR-1: a node's or a condition's
#    instance-dict hook reaches Python callers only; an SDK instance's own
#    Activate is called ─────────────────────────────────────────────────────

def test_an_instance_dict_node_hook_is_not_called_by_the_walk():
    seen = []
    gate = _gated([TGCondition()])
    gate._on_activated = lambda: seen.append("own _on_activated")
    leaf = _leaf("plain")
    leaf._on_activated = lambda: seen.append("leaf _on_activated")
    root = PriorityListAI_Create(None, "root")
    root.AddAI(gate, 0)
    gate.SetContainedAI(leaf)
    ai_driver.tick_ai(root, 0.0)
    assert seen == []
    assert gate.GetConditions()[0].IsActive() == 1   # the C hook ran
    gate._on_activated()
    leaf._on_activated()
    assert seen == ["own _on_activated", "leaf _on_activated"]


def test_set_inactive_runs_the_c_hook_never_an_instance_or_patched_one(
        monkeypatch):
    """Ruling OVR-1: ArtificialIntelligence.SetInactive (C) runs the C
    `_on_deactivated` of the node's kind (ConditionalAI's: its conditions'
    C SetInactive), never an instance attribute or a class patch of it."""
    seen = []
    cond = TGCondition()
    gate = _gated([cond])
    ai_driver.tick_ai(gate, 0.0)
    assert cond.IsActive() == 1
    gate._on_deactivated = lambda: seen.append("instance")
    monkeypatch.setattr(ConditionalAI, "_on_deactivated",
                        lambda self: seen.append("class"))
    gate.SetInactive()
    assert seen == []
    assert cond.IsActive() == 0
    assert not ai_fields.attr(gate, "_is_active_in_tree")


def test_an_instance_dict_condition_set_active_is_not_called_by_the_walk():
    seen = []
    cond = TGCondition()
    cond.SetActive = lambda *a: seen.append("own SetActive")
    script = _script_cond([])
    script.SetActive = lambda *a: seen.append("own script SetActive")
    ai_driver.tick_ai(_gated([cond, script]), 0.0)
    assert seen == []
    assert cond.IsActive() == 1 and script.IsActive() == 1
    cond.SetActive()
    script.SetActive()
    assert seen == ["own SetActive", "own script SetActive"]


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

def test_off_the_main_thread_the_active_write_is_refused(monkeypatch):
    """AB-2 (C runtime phase 2 Task 17): a condition's `_active` is a record
    member written on the main thread only; off it SetActive is refused
    FIRST (RuntimeError), so the instance hook does not run and nothing is
    written (the descriptor used to queue the write)."""
    import threading
    from engine.appc import native_combat as nc
    log = []
    cond = _script_cond(log)
    fid = nc._fid("cond_active")
    code = nc._push_code("PUSH_INT")
    monkeypatch.setattr(nc, "_MAIN_IDENT", threading.get_ident() + 1)
    with pytest.raises(RuntimeError, match="main thread"):
        cond.SetActive()
    assert log == []
    monkeypatch.undo()
    nc.drain()
    assert _h.combat_get_scalar(handle_of(cond), fid, code) == 0
    assert cond.IsActive() == 0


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
        ai_fields.set(c, "_instance", _NamedRecorder(name, log))
        c.SetStatus(1)
        conds[name] = c
        leaf = PlainAI(None, name + "leaf")
        ai_fields.set(leaf, "_script_instance", _FocusScript(name + "leaf", log))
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
    ai_fields.set(other_cond, "_instance", _NamedRecorder("Other", log))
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
    ai_fields.set(remover, "_script_instance", Remover())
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


# ── Task B4: the tree detach (`aitree_deactivate_tree`) and the root end ────
#
# Spec §5.2 B-E5, §5.3: ShipClass's detach (C since phase 2 Task 13) calls
# `_h.aitree_deactivate_tree(root)`, which walks the rows in
# `GetAllAIsInTree` order (self; `_ais` in list order; then
# `_contained_ai`; duplicates kept): per node, LostFocus where `HasFocus()`,
# then the SetInactive edge; then the root's two lists written []. The root
# end of a US_DONE tree reads `ain_done_fired` and the ship row's `ai_root`
# and goes to the `root_done` op only to call ClearAI (or `fire_ai_done`).

from engine.appc.ai import ArtificialIntelligence, SequenceAI_Create  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402


def _ship(name="S"):
    s = ShipClass()
    s.SetName(name)
    return s


def _focus_leaf(name, log, cls=None):
    leaf = PlainAI(None, name)
    ai_fields.set(leaf, "_script_instance", (cls or _FocusScript)(name, log))
    return leaf


def _named_cond(name, log, status=1):
    c = ConditionScript()
    ai_fields.set(c, "_instance", _NamedRecorder(name, log))
    c.SetStatus(status)
    return c


def _status_gate(name, conds, contained):
    gate = ConditionalAI_Create(None, name)
    gate.SetEvaluationFunction(
        lambda *s, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT:
        ACTIVE if all(s) else DORMANT)
    for c in conds:
        gate.AddCondition(c)
    gate.SetContainedAI(contained)
    return gate


def test_the_detach_has_no_python_body():
    """The Python forwarder is gone (C runtime phase 2 Task 13): ShipClass's
    C SetAI / ClearAI call the tree detach's C function
    (native/src/host/ships_native.cc retire_ai_tree); tests call its
    binding."""
    assert hasattr(_h, "aitree_deactivate_tree")
    assert not hasattr(ShipClass, "_deactivate_ai_tree")


def test_the_detach_runs_lostfocus_before_setinactive_in_tree_order():
    """Per node in GetAllAIsInTree order: a gate's condition Deactivate
    (its SetInactive edge) before the LostFocus of the leaf below it, the
    leaf's own LostFocus; the latches and the root lists cleared."""
    log = []
    cond = _named_cond("C", log)
    leaf = _focus_leaf("leaf", log)
    gate = _status_gate("gate", [cond], leaf)
    root = PriorityListAI_Create(None, "root")
    root.AddAI(gate, 0)
    ai_driver.tick_ai(root, 0.0)
    assert log == [("GotFocus", "leaf"), ("Activate", "C")]
    del log[:]
    # the leaf's own `_on_deactivated` is never called (Ruling OVR-1)
    leaf._on_deactivated = lambda: log.append(("deactivated", leaf.HasFocus()))
    _h.aitree_deactivate_tree(root)
    assert log == [("Deactivate", "C"), ("LostFocus", "leaf")]
    assert leaf.HasFocus() == 0 and ai_fields.attr(leaf, "_got_focus_called") is False
    assert all(not ai_fields.attr(n, "_is_active_in_tree") for n in (root, gate, leaf))
    assert cond.IsActive() == 0
    assert ai_fields.attr(root, "_focused_preprocessors") == [] and ai_fields.attr(root, "_active_nodes") == []


def test_the_detach_visits_a_duplicate_twice_but_its_edges_once():
    log = []
    leaf = _focus_leaf("leaf", log)
    seq = SequenceAI_Create(None, "seq")
    seq.AddAI(leaf)
    seq.AddAI(leaf)
    ai_driver.tick_ai(seq, 0.0)
    del log[:]
    assert [n.GetName() for n in seq.GetAllAIsInTree()] == [
        "seq", "leaf", "leaf"]
    _h.aitree_deactivate_tree(seq)
    assert log == [("LostFocus", "leaf")]


def test_the_detach_writes_the_root_lists_even_when_never_walked():
    root = _leaf("never")
    with pytest.raises(AttributeError):
        ai_fields.attr(root, "_active_nodes")
    _h.aitree_deactivate_tree(root)
    assert ai_fields.attr(root, "_active_nodes") == [] and ai_fields.attr(root, "_focused_preprocessors") == []


def test_a_detach_with_no_hooks_makes_no_python_call():
    """The rows prove every edge has nothing to call: no op runs (the root
    lists were already empty and set)."""

    class NoHooks:
        def Update(self):
            return US_ACTIVE

        def GetNextUpdateTime(self):
            return 100.0

    leaf = PlainAI(None, "leaf")
    ai_fields.set(leaf, "_script_instance", NoHooks())
    gate = _gated([TGCondition()])
    gate.SetContainedAI(leaf)
    root = PriorityListAI_Create(None, "root")
    root.AddAI(gate, 0)
    ai_driver.tick_ai(root, 0.0)
    ai_fields.set(root, "_focused_preprocessors", [])
    ai_fields.set(root, "_active_nodes", [])
    before = _h.aitree_bridge_counts()
    _h.aitree_deactivate_tree(root)
    after = _h.aitree_bridge_counts()
    moved = {k: after[k] - before[k] for k in after
             if after[k] != before[k] and k not in ("walks",
                                                    "bridge_free_walks")}
    assert moved == {}, moved
    assert leaf.HasFocus() == 0 and not ai_fields.attr(gate, "_is_active_in_tree")


def test_hooks_patched_late_on_a_class_a_base_or_an_instance_are_called(
        monkeypatch):
    """The detach skips a hook only where the identity checks prove it
    absent: a LostFocus / `_on_deactivated` / Deactivate added after the
    rows decided (on the class, a base, or the instance) is called."""
    for where in ("class", "base", "instance"):
        log = []

        class Base:
            def __init__(self, name, log):
                self.name = name
                self.log = log

            def Update(self):
                return US_ACTIVE

            def GetNextUpdateTime(self):
                return 100.0

        class Script(Base):
            pass

        class CondBase:
            def __init__(self, log):
                self.log = log

        class CondInst(CondBase):
            pass

        leaf = PlainAI(None, "leaf")
        ai_fields.set(leaf, "_script_instance", Script("leaf", log))
        cond = ConditionScript()
        ai_fields.set(cond, "_instance", CondInst(log))
        cond.SetStatus(1)
        gate = _status_gate("gate", [cond], leaf)
        ai_driver.tick_ai(gate, 0.0)
        assert log == []
        lost = lambda self=None: log.append("LostFocus")          # noqa: E731
        deact = lambda self=None: log.append("Deactivate")        # noqa: E731
        if where == "class":
            Script.LostFocus = lost
            CondInst.Deactivate = deact
        elif where == "base":
            Base.LostFocus = lost
            CondBase.Deactivate = deact
        else:
            leaf._script_instance.LostFocus = lambda: lost()
            cond._instance.Deactivate = lambda: deact()
        _h.aitree_deactivate_tree(gate)
        assert log == ["Deactivate", "LostFocus"], (where, log)


def test_a_node_hook_patched_on_after_construction_is_not_called_by_the_detach(
        monkeypatch):
    """Ruling OVR-1: the detach runs the C `_on_deactivated` of each node's
    kind; a patch of the class or an instance attribute is never called."""
    seen = []
    gate = _gated([TGCondition()])
    ai_driver.tick_ai(gate, 0.0)
    stock = ConditionalAI._on_deactivated

    def on_deactivated(self):
        seen.append(self)
        stock(self)
    monkeypatch.setattr(ConditionalAI, "_on_deactivated", on_deactivated)
    _h.aitree_deactivate_tree(gate)
    assert seen == []
    assert gate.GetConditions()[0].IsActive() == 0   # the C hook ran
    leaf = _leaf("own")
    ai_driver.tick_ai(leaf, 0.0)
    leaf._on_deactivated = lambda: seen.append("own")
    _h.aitree_deactivate_tree(leaf)
    assert seen == []
    assert not ai_fields.attr(leaf, "_is_active_in_tree")


def test_a_node_removed_by_a_hook_is_released_with_the_list(monkeypatch):
    """The tree list holds every node until the loop ends (Python's list):
    a node a LostFocus removed from the tree is still visited (its
    SetInactive edge runs: a ConditionalAI's C hook, whose condition's SDK
    instance logs its Deactivate; Ruling OVR-1: a node's own
    `_on_deactivated` is never called), outlives the LostFocus of the node
    after it, is finalised when the list goes, before the root lists are
    cleared (whose keep held a departed node, finalised then). Every object
    here is acyclic and the collector is off: each finaliser runs at a
    refcount drop, nowhere else."""
    import gc
    log = []

    class Dropped(ConditionalAI):
        def __del__(self):
            log.append("del B")

    class EdgeLog:
        def Deactivate(self):
            log.append("SetInactive B")

    class Departed(PlainAI):
        def __del__(self):
            log.append("del X")

    root = PriorityListAI_Create(None, "root")
    x = Departed(None, "X")
    ai_fields.set(x, "_script_instance", _FocusScript("X", []))
    root.AddAI(x, 0)
    ai_driver.tick_ai(root, 0.0)          # X is in the root's lists
    _h.aitree_release_walk_state()        # and only there, once removed
    root.RemoveAI(x)
    del x
    assert "del X" not in log

    class Remover(_FocusScript):
        def LostFocus(self):
            super().LostFocus()
            root.RemoveAI(holder.pop())
            log.append("removed")

    holder = []
    a = _focus_leaf("A", log, Remover)
    b = Dropped(None, "B")
    b_cond = ConditionScript()
    ai_fields.set(b_cond, "_instance", EdgeLog())
    b.AddCondition(b_cond)
    del b_cond
    c = _focus_leaf("C", log)
    root.AddAI(a, 1)
    root.AddAI(b, 2)
    root.AddAI(c, 3)
    holder.append(b)
    ai_fields.set(a, "_has_focus", True)
    ai_fields.set(b, "_is_active_in_tree", True)
    ai_fields.set(c, "_has_focus", True)
    del b
    was = gc.isenabled()
    gc.disable()
    try:
        _h.aitree_deactivate_tree(root)
    finally:
        if was:
            gc.enable()
    assert log == [("LostFocus", "A"), "removed", "SetInactive B",
                   ("LostFocus", "C"), "del B", "del X"], log


def test_a_lostfocus_exception_is_reported_and_a_base_exception_propagates(
        monkeypatch):
    reports = []
    monkeypatch.setattr(ai_driver, "_report_script_error",
                        lambda ai, t, e, tb: reports.append((ai, t)))

    class Raises(_FocusScript):
        def LostFocus(self):
            raise ValueError("boom")

    leaf = _focus_leaf("leaf", [], Raises)
    gate = _gated([TGCondition()])
    gate.SetContainedAI(leaf)
    ai_driver.tick_ai(gate, 0.0)
    _h.aitree_deactivate_tree(gate)
    assert reports == [(leaf, ValueError)]
    assert leaf.HasFocus() == 0 and not ai_fields.attr(leaf, "_is_active_in_tree")
    assert ai_fields.attr(gate, "_active_nodes") == []

    class Stop(BaseException):
        pass

    class Halts(_FocusScript):
        def LostFocus(self):
            raise Stop()

    leaf2 = _focus_leaf("leaf2", [], Halts)
    gate2 = _gated([TGCondition()])
    gate2.SetContainedAI(leaf2)
    ai_driver.tick_ai(gate2, 0.0)
    with pytest.raises(Stop):
        _h.aitree_deactivate_tree(gate2)
    assert ai_fields.attr(leaf2, "_is_active_in_tree")           # never reached its SetInactive
    assert ai_fields.attr(gate2, "_active_nodes") != []          # the lists were not cleared


def test_a_cyclic_tree_raises_recursion_error_before_any_hook():
    log = []
    seq = SequenceAI_Create(None, "seq")
    seq.AddAI(_focus_leaf("leaf", log))
    seq.AddAI(seq)
    with pytest.raises(RecursionError):
        _h.aitree_deactivate_tree(seq)
    assert log == []


def test_a_root_with_no_row_is_detached_through_its_attributes():
    """An AI slot holding a non-engine object (the tests' `object()`
    markers): no GetAllAIsInTree, nothing to do, as before."""
    assert _h.aitree_deactivate_tree(object()) is None


def test_a_foreign_node_lists_its_tree_through_get_all_ais_in_tree():
    """A node class the rows cannot follow (not a stock kind): the tree is
    the root's own GetAllAIsInTree (the `tree_nodes` op)."""
    log = []
    hidden = _focus_leaf("hidden", log)

    class Foreign(ArtificialIntelligence):
        def GetAllAIsInTree(self):
            return [self, hidden]

    foreign = Foreign(None, "foreign")
    root = PriorityListAI_Create(None, "root")
    root.AddAI(foreign, 0)
    ai_fields.set(hidden, "_has_focus", True)
    d0 = _h.aitree_bridge_counts()
    _h.aitree_deactivate_tree(root)
    assert _h.aitree_bridge_counts()["tree_nodes"] - d0["tree_nodes"] == 1
    assert log == [("LostFocus", "hidden")]


def test_off_the_main_thread_the_detach_is_refused(monkeypatch):
    """AB-2 (C runtime phase 2 Task 17): the detach off the main thread is
    refused FIRST (RuntimeError): no LostFocus runs, no latch is written."""
    import threading
    from engine.appc import native_combat as nc
    log = []
    leaf = _focus_leaf("leaf", log)
    ai_driver.tick_ai(leaf, 0.0)
    del log[:]
    fid = nc._fid("ain_has_focus")
    code = nc._push_code("PUSH_INT")
    monkeypatch.setattr(nc, "_MAIN_IDENT", threading.get_ident() + 1)
    with pytest.raises(RuntimeError, match="main thread"):
        _h.aitree_deactivate_tree(leaf)
    assert log == []
    monkeypatch.undo()
    nc.drain()
    assert _h.combat_get_scalar(handle_of(leaf), fid, code) == 1


# ── the attribute body (B4 review m-2) ──────────────────────────────────────
#
# `detach_by_attributes` (aitree.cc) is the body for a root with no AiNode
# row that has a GetAllAIsInTree (duck AIs); an off-main detach is refused
# before it (the test above). It is compared here with the old Python body, frozen at b5a32ad60^ -- the
# oracle -- whose departure, under Ruling OVR-1 option A (fix round 2 F4f),
# is `_dispatch_lost_focus`'s C body (aitree_run), as the native detach
# calls it directly, not the ai_driver global by name:

def _old_detach(ai):
    get_tree = getattr(ai, "GetAllAIsInTree", None)
    if not callable(get_tree):
        return
    for node in get_tree():
        if node.HasFocus():
            _h.aitree_run("_dispatch_lost_focus", ai_driver.__dict__, node)
        set_inactive = getattr(node, "SetInactive", None)
        if callable(set_inactive):
            set_inactive()
    ai_fields.set(ai, "_focused_preprocessors", [])
    ai_fields.set(ai, "_active_nodes", [])


class _Gone(Exception):
    pass


class _Stop(BaseException):
    pass


class _Duck:
    """A row-less AI-like object that logs each call and its finaliser."""

    def __init__(self, name, log, focus=False, raise_in=None):
        self.__dict__.update(name=name, log=log, focus=focus,
                             raise_in=raise_in)

    def HasFocus(self):
        self.log.append(("HasFocus", self.name))
        return self.focus

    def SetInactive(self):
        log, name, raise_in = self.log, self.name, self.raise_in
        del self            # the traceback's frame holds no member
        log.append(("SetInactive", name))
        if raise_in == "SetInactive":
            raise _Gone(name)

    def __setattr__(self, name, value):
        self.log.append(("set", self.name, name, value))
        object.__setattr__(self, name, value)

    def __del__(self):
        self.log.append(("del", self.name))


def _duck_root(log, members):
    root = _Duck("root", log)
    object.__setattr__(root, "GetAllAIsInTree", members)
    return root


def _both(monkeypatch, scenario):
    """`scenario(detach, log)` run with the old body and with the binding,
    each departure (`_dispatch_lost_focus`'s C body, which both bodies call)
    replaced by a logger through its TEST-ONLY seam
    (aitree_set_lost_focus_observer; OVR-1 fix round 2 F4f: the patch of
    the ai_driver global is no longer called by either). Returns the two logs, each with its ("raised", ...)
    entry moved to the end: the old body's frame locals live on in the
    traceback until the caller's except block ends, the binding's are
    released at its return (the accepted divergence, B4 review (1)); the
    ORDER of the releases is what is compared."""
    out = []
    for detach in (_old_detach, _h.aitree_deactivate_tree):
        log = []

        def lost(node, body, _log=log):
            name, raise_in = node.name, node.raise_in
            del node, body  # the traceback's frame holds no member
            _log.append(("LostFocus", name))
            if raise_in in ("LostFocus", "Stop"):
                raise (_Stop if raise_in == "Stop" else _Gone)(name)
        _h.aitree_set_lost_focus_observer(lost)
        try:
            scenario(detach, log)
        finally:
            _h.aitree_set_lost_focus_observer(None)
        out.append([e for e in log if e[0] != "raised"]
                   + [e for e in log if e[0] == "raised"])
    return out


def test_the_attribute_body_visits_in_list_order_then_stores_the_lists(
        monkeypatch):
    def scenario(detach, log):
        a = _Duck("a", log, focus=True)
        b = _Duck("b", log)
        root = _duck_root(log, lambda: [a, b, a])
        detach(root)
        del a, b, root
    old, new = _both(monkeypatch, scenario)
    assert new == old
    assert old[:8] == [
        ("HasFocus", "a"), ("LostFocus", "a"), ("SetInactive", "a"),
        ("HasFocus", "b"), ("SetInactive", "b"),
        ("HasFocus", "a"), ("LostFocus", "a"), ("SetInactive", "a")]
    assert [e[2] for e in old if e[0] == "set"] == [
        "_focused_preprocessors", "_active_nodes"]


def test_an_iterator_error_propagates_and_stores_no_list(monkeypatch):
    def scenario(detach, log):
        def tree():
            yield _Duck("a", log)
            raise _Gone("tree")
        root = _duck_root(log, tree)
        try:
            detach(root)
        except _Gone as e:
            log.append(("raised", str(e)))
        del root
    old, new = _both(monkeypatch, scenario)
    assert new == old
    assert ("raised", "tree") in old
    assert not [e for e in old if e[0] == "set"]


@pytest.mark.parametrize("where", ["LostFocus", "SetInactive", "Stop"])
def test_an_error_releases_the_iterator_then_node_then_set_inactive(
        where, monkeypatch):
    """CPython 3.11's unwind: the value stack (the generator) first, then
    `node`, then `set_inactive` (the previous node's bound method while a
    LostFocus raised). Nothing else holds the members, so their finalisers
    show the order; the exception (its traceback holds the old body's
    frame) is dropped before the order is read."""
    def scenario(detach, log):
        def tree():
            try:
                yield _Duck("x", log)
                yield _Duck("y", log, focus=where != "SetInactive",
                            raise_in=where)
                yield _Duck("z", log)
            finally:
                log.append(("closed",))
        root = _duck_root(log, tree)
        try:
            detach(root)
        except (_Gone, _Stop) as e:
            log.append(("raised", type(e).__name__))
        del root
    old, new = _both(monkeypatch, scenario)
    assert new == old
    tail = [e for e in old if e[0] in ("closed", "del", "raised")]
    raised = ("raised", "_Stop" if where == "Stop" else "_Gone")
    if where == "SetInactive":
        # `set_inactive` is the stopped node's own: x went at its rebind
        assert tail == [("del", "x"), ("closed",), ("del", "y"),
                        ("del", "root"), raised]
    else:
        assert tail == [("closed",), ("del", "y"), ("del", "x"),
                        ("del", "root"), raised]
    assert not [e for e in old if e[0] == "set"]


# ── a patched GetAllAIsInTree on a stock tree (THE PATCH RULE) ──────────────

@pytest.mark.parametrize("where", ["instance", "class"])
def test_a_patched_get_all_ais_in_tree_on_a_stock_tree_is_not_called(
        where, monkeypatch):
    """THE PATCH RULE (controller ruling on the A+B review I-1; ai_walk.h;
    it supersedes the B4 review m-3 premise that GetAllAIsInTree is "App
    (SWIG) surface": the SDK's App.py binds none), as restated by Ruling
    OVR-1 (option A): SDK-forced Python hooks (a condition instance's
    Activate / Deactivate, a focus instance's GotFocus / LostFocus, builder
    and SDK block functions, script-instance hooks) are CALLED; a node's or
    condition's own App-side hooks (a condition's SetActive / SetInactive,
    `_on_activated` / `_on_deactivated`, the ship's ClearAI) run their C
    bodies and a patch or override of them is NOT called; tree-STATE READS
    (HasFocus, GetAI, GetAllAIsInTree, GetStatus, IsActive, ...) are read
    from the rows and a patch is not seen. So the
    detach lists a stock tree on the rows and never calls a GetAllAIsInTree
    override -- on the instance or patched on the stock class -- and runs
    no `tree_nodes` op, while the LostFocus edge behind it is called. (A
    NotStock node still sends its tree to its own GetAllAIsInTree:
    test_a_foreign_node_lists_its_tree_through_get_all_ais_in_tree.)"""
    from engine.appc.ai import PriorityListAI
    log = []
    leaf = _focus_leaf("leaf", log)
    root = PriorityListAI_Create(None, "root")
    root.AddAI(leaf, 0)
    ai_driver.tick_ai(root, 0.0)
    del log[:]
    extra = _focus_leaf("extra", log)
    ai_fields.set(extra, "_has_focus", True)

    def patched(self=None):
        log.append(("GetAllAIsInTree",))
        return [root, leaf, extra]
    if where == "instance":
        root.GetAllAIsInTree = patched
    else:
        monkeypatch.setattr(PriorityListAI, "GetAllAIsInTree", patched)
    d0 = _h.aitree_bridge_counts()
    _h.aitree_deactivate_tree(root)
    assert _h.aitree_bridge_counts()["tree_nodes"] == d0["tree_nodes"]
    assert log == [("LostFocus", "leaf")]


# ── the HelmMenuHandlers graft and a Warp leaf through ClearAI ──────────────

def test_the_graft_idiom_refires_activate_and_gotfocus():
    """HelmMenuHandlers.OverrideAIInternal: the old tree grafted under an
    override at priority 2, `ClearAI(0, old)`, `SetAI(override)`; once the
    order is done the old tree re-activates AND re-focuses."""
    log = []
    s = _ship("Helm")
    cond = _named_cond("C", log)
    old_leaf = _focus_leaf("old", log)
    old = PriorityListAI_Create(s, "old")
    old.AddAI(_status_gate("gate", [cond], old_leaf), 1)
    s.SetAI(old)
    ai_driver.tick_ai(s.GetAI(), 0.0)
    assert log == [("GotFocus", "old"), ("Activate", "C")]
    del log[:]

    class Order(_FocusScript):
        def Update(self):
            return ai_driver.US_DONE

    ov = PriorityListAI_Create(s, "override")
    ov.AddAI(s.GetAI(), 2)
    ov.AddAI(_focus_leaf("order", log, Order), 1)
    s.ClearAI(0, old)
    assert log == [("Deactivate", "C"), ("LostFocus", "old")]
    assert ai_fields.attr(old, "_active_nodes") == [] and ai_fields.attr(old, "_focused_preprocessors") == []
    s.SetAI(ov)
    del log[:]
    for t in (1.0, 2.0, 3.0):
        ai_driver.tick_ai(s.GetAI(), t)
    assert ("Activate", "C") in log and ("GotFocus", "old") in log, log


def test_a_warp_leaf_lostfocus_through_clear_ai_reenables_collisions():
    from tests.helpers import sdk_ai_world
    from engine.appc import ai
    sdk_ai_world.retire_previous_side()
    (ship,), _target = sdk_ai_world.world()
    warp = ai.PlainAI_Create(ship, "WarpLeaf")
    warp.SetScriptModule("Warp")
    ship.SetAI(warp)
    ai_driver.tick_ai(ship.GetAI(), 1.0 / 60.0)
    inst = warp.GetScriptInstance()
    inst.bCollisionsDisabled = 1
    ship.SetCollisionsOn(0)
    assert not ship.CanCollide()
    assert warp.HasFocus()
    ship.ClearAI()
    assert ship.CanCollide()
    assert ship.GetAI() is None


# ── the root end of a US_DONE tree ──────────────────────────────────────────

class _DoneScript(_FocusScript):
    def __init__(self, name, log, on_update=None):
        super().__init__(name, log)
        self.on_update = on_update

    def Update(self):
        if self.on_update is not None:
            self.on_update()
        return ai_driver.US_DONE


def _done_ship(monkeypatch, name, log, on_update=None):
    from tests.helpers.ai_rows import roster_sets
    s = _ship(name)
    s.SetAI(_focus_leaf(name + "L", log,
                        lambda n, lg: _DoneScript(n, lg, on_update)))
    roster_sets(monkeypatch, [("S", [s])])
    monkeypatch.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", 0)
    return s


def _observe_clear_ai(ship):
    """`ship`'s ClearAI calls as native code makes them (the root end
    calls ShipClass's C ClearAI: Ruling OVR-1 slice 4g, consent #8), at the
    TEST-ONLY App-call observer (the conftest per-test reset clears it):
    the list of their argument tuples; the body runs."""
    cleared = []

    def observe(obj, name, args, body):
        if obj is ship and name == "ClearAI":
            cleared.append(args)
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)
    return cleared


def test_a_done_installed_root_is_cleared_and_its_flag_is_the_row(
        monkeypatch):
    """The root end clears an installed done root through ShipClass's C
    ClearAI: an instance ClearAI is not called (option A); a Python caller
    still reaches it."""
    from engine.appc import native_combat as nc
    log = []
    s = _done_ship(monkeypatch, "I", log)
    root = s.GetAI()
    cleared = _observe_clear_ai(s)
    patched = []
    s.ClearAI = lambda *a: patched.append(a)
    with pytest.raises(AttributeError):
        ai_fields.attr(root, "_done_event_fired")
    ai_driver.tick_all_ai(1.0)
    assert cleared == [()]
    assert patched == []
    assert s.GetAI() is None
    assert ai_fields.attr(root, "_done_event_fired") is True
    assert "_done_event_fired" not in root.__dict__  # owned-guard: the row is the only copy
    assert _h.combat_get_scalar(handle_of(root), nc._fid("ain_done_fired"),
                                nc._push_code("PUSH_INT")) == 1
    assert log[-1] == ("LostFocus", "IL")     # ClearAI's detach
    s.ClearAI()                               # a Python caller
    assert patched == [()]


def test_a_done_root_replaced_by_its_own_update_makes_no_op(monkeypatch):
    log = []
    holder = {}

    def replace():
        if "s" in holder:
            holder["s"].SetAI(_leaf("next"))
            del holder["s"]

    s = _done_ship(monkeypatch, "H", log, replace)
    holder["s"] = s
    root = s.GetAI()
    cleared = _observe_clear_ai(s)
    d0 = _h.aitree_bridge_counts()
    ai_driver.tick_all_ai(1.0)
    assert cleared == []
    assert ai_fields.attr(root, "_done_event_fired") is True
    assert s.GetAI().GetName() == "next"
    assert _h.aitree_bridge_counts()["root_done"] == d0["root_done"]


def test_a_done_root_on_a_ship_without_clear_ai_fires_ai_done_through_c(
        monkeypatch):
    """(Name kept: the gate tiers list it.) Ruling OVR-1 slice 4g (option
    A, Mark's consent #8): an instance
    ``ClearAI = None`` is not consulted; the root end calls ShipClass's C
    ClearAI, which announces through fire_ai_done's C function (slice 3:
    seen through its TEST-ONLY observer), never a patched
    ``ai_driver.fire_ai_done``. (Until slice 4g a non-callable ClearAI
    sent the root end to fire_ai_done directly, the root left installed.)"""
    log = []
    s = _done_ship(monkeypatch, "N", log)
    root = s.GetAI()
    s.ClearAI = None
    cleared = _observe_clear_ai(s)
    fired, patched = [], []
    monkeypatch.setattr(ai_driver, "fire_ai_done",
                        lambda ship, ai: patched.append((ship, ai)))

    def observer(ship, ai, body):
        fired.append((ship, ai))
        return body(ship, ai)
    _h.ai_set_fire_ai_done_observer(observer)
    ai_driver.tick_all_ai(1.0)
    assert cleared == [()]
    assert fired == [(s, root)] and patched == []
    assert s.GetAI() is None and ai_fields.attr(root, "_done_event_fired") is True
    # Fired once: the next walk makes no op at all.
    d0 = _h.aitree_bridge_counts()
    ai_driver.tick_all_ai(2.0)
    assert fired == [(s, root)] and patched == [] and cleared == [()]
    assert _h.aitree_bridge_counts()["root_done"] == d0["root_done"]


# ── the walk is main-thread only (A+B review M-1) ───────────────────────────
# Since Track B the walk writes owned fields straight into the rows
# (`cond_active`, the focus latches, `ain_done_fired`, the verdicts), so a
# walk off the main thread would race an older queued push of the same
# field (the lost update B1 review M-3 closed for the forwarders). Ruled
# (our design): every walk entry raises RuntimeError off the main thread
# (`native_combat._MAIN_IDENT`, the descriptors' own test) before anything
# is walked, read or written. The Python-callable forwarders that branch
# off main (condition_set_active, `_dispatch_lost_focus`, the detach, the
# mutators) are the off-main paths, above.

def _off_main(mp):
    import threading
    from engine.appc import native_combat as nc
    mp.setattr(nc, "_MAIN_IDENT", threading.get_ident() + 1)


def _walked_tree(log):
    cond = _named_cond("C", log)
    leaf = _focus_leaf("leaf", log)
    root = PriorityListAI_Create(None, "root")
    root.AddAI(_status_gate("gate", [cond], leaf), 0)
    return root, cond, leaf


@pytest.mark.parametrize("entry", ["tick_ai", "_tick_priority_list"])
def test_a_walk_off_the_main_thread_raises_before_anything_runs(entry):
    log = []
    root, cond, leaf = _walked_tree(log)
    d0 = _h.aitree_bridge_counts()
    with pytest.MonkeyPatch.context() as mp:
        _off_main(mp)
        with pytest.raises(RuntimeError, match="main thread"):
            getattr(ai_driver, entry)(root, 0.0)
    assert log == []
    assert _h.aitree_bridge_counts() == d0
    assert not ai_fields.attr(leaf, "_is_active_in_tree") and cond.IsActive() == 0
    # On the main thread again the same tree walks as ever.
    ai_driver.tick_ai(root, 0.0)
    assert ("GotFocus", "leaf") in log and ("Activate", "C") in log


def test_the_roster_off_the_main_thread_raises_before_any_ship_walks(
        monkeypatch):
    from tests.helpers.ai_rows import roster_sets
    log = []
    s = _ship("M")
    root, cond, leaf = _walked_tree(log)
    s.SetAI(root)
    roster_sets(monkeypatch, [("S", [s])])
    with pytest.MonkeyPatch.context() as mp:
        _off_main(mp)
        with pytest.raises(RuntimeError, match="main thread"):
            ai_driver.tick_all_ai(0.0)
    assert log == [] and not ai_fields.attr(leaf, "_is_active_in_tree")
    ai_driver.tick_all_ai(0.0)
    assert ("GotFocus", "leaf") in log


def test_a_walk_on_another_real_thread_raises():
    import threading
    log = []
    root, _cond, leaf = _walked_tree(log)
    out = []

    def run():
        try:
            ai_driver.tick_ai(root, 0.0)
        except BaseException as e:          # noqa: BLE001 - handed back
            out.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join(10.0)
    assert len(out) == 1 and type(out[0]) is RuntimeError, out
    assert "main thread" in str(out[0])
    assert log == [] and not ai_fields.attr(leaf, "_is_active_in_tree")
