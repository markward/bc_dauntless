"""Native App layer Stage 9+10 Task B2: the focus edges are native.

Spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §5.2
B-E4, §5.3. The walk core (native/src/combat/src/ai_walk.cc) keeps the
pending GotFocus queue itself (`queue_got_focus`, the root end's flush, the
rollback's cut) and decides each departure; Python runs only through the
`focus_hook` op, for a GotFocus / LostFocus the rows say exists or cannot
rule out (the node's focus instance's GotFocus / LostFocus flags, Stage 9+10
Task A2, trusted only on a PlainAI / PreprocessingAI row and only while the
native identity check says the class still answers as when the flag was
decided: B1's rule, a method patched on afterwards is CALLED).

* an arrival and a departure on instances with no hook make no op;
* a hook patched onto the instance's class, or a base, or set on the
  instance itself, is called;
* a hook patched on between the queue and the flush is called;
* GotFocus runs on the instance captured at the queue, which lives until
  the flush is done (Python's pending list held it);
* every captured instance is released (no keep left after a walk);
* a node the rows cannot describe takes the Python path;
* `_dispatch_lost_focus` forwards to the same body (and off the main
  thread writes through the descriptors' queue).
"""
from tests.helpers import main_thread
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import _dauntless_host as _h

from engine.appc import ai_driver
from engine.appc.ai import (
    ArtificialIntelligence, ConditionalAI, ConditionalAI_Create, PlainAI,
    PreprocessingAI, PriorityListAI_Create, TGCondition)
from tests.helpers import ai_fields

US_ACTIVE = ai_driver.US_ACTIVE
US_DORMANT = ai_driver.US_DORMANT
PS_NORMAL = PreprocessingAI.PS_NORMAL


class _Bare:
    """A leaf script with no focus hooks."""

    def Update(self):
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 100.0


class _Hooks(_Bare):
    def __init__(self, name, log):
        self.name = name
        self.log = log

    def GotFocus(self):
        self.log.append(("GotFocus", self.name))

    def LostFocus(self):
        self.log.append(("LostFocus", self.name))


def _leaf(inst, name="leaf"):
    ai = PlainAI(None, name)
    ai_fields.set(ai, "_script_instance", inst)
    return ai


def _switch(on, first, second):
    """A root walking `first` while on[0], else `second`."""
    gate = ConditionalAI_Create(None, "gate")
    cond = TGCondition()
    cond.SetStatus(1)
    gate.AddCondition(cond)
    gate.SetEvaluationFunction(
        lambda _s: US_ACTIVE if on[0] else US_DORMANT)
    gate.SetContainedAI(first)
    root = PriorityListAI_Create(None, "root")
    root.AddAI(gate, 0)
    root.AddAI(second, 1)
    return root


def _ops():
    return _h.aitree_bridge_counts()["focus_hook"]


def test_the_old_focus_ops_are_gone():
    counts = _h.aitree_bridge_counts()
    for gone in ("queue_got_focus", "flush_got_focus", "pending_truncate",
                 "lost_focus"):
        assert gone not in counts, gone
    assert "focus_hook" in counts


def test_an_arrival_and_a_departure_with_no_hooks_make_no_focus_op():
    on = [True]
    a, b = _leaf(_Bare(), "a"), _leaf(_Bare(), "b")
    root = _switch(on, a, b)
    ai_driver.tick_ai(root, 0.0)
    before = _ops()
    on[0] = False                  # a departs, b arrives
    ai_driver.tick_ai(root, 1.0)
    on[0] = True                   # and back
    ai_driver.tick_ai(root, 2.0)
    assert _ops() == before
    assert a.HasFocus() and ai_fields.attr(a, "_got_focus_called")
    assert not b.HasFocus() and not ai_fields.attr(b, "_got_focus_called")
    assert _h.aitree_focus_capture_count() == 0


def test_an_edge_only_walk_with_no_hooks_makes_no_python_call():
    """The exit statement (spec §5.2) for the focus edges: a handover
    between leaves whose instances define no focus hook, nothing due,
    makes no call into Python (`python_calls`)."""
    a, b = _leaf(_Bare(), "a"), _leaf(_Bare(), "b")
    root = PriorityListAI_Create(None, "root")
    root.AddAI(a, 0)
    root.AddAI(b, 1)
    ai_driver.tick_ai(root, 0.0)            # a's first, due visit
    ai_fields.set(a, "_next_update_time", 100.0)
    ai_fields.set(b, "_next_update_time", 100.0)
    ai_driver.tick_ai(root, 1.0)
    ai_fields.set(a, "_status", ai_driver.US_DONE)  # the list moves on to b
    before = _h.aitree_bridge_counts()
    ai_driver.tick_ai(root, 2.0)
    after = _h.aitree_bridge_counts()
    assert b.HasFocus() and ai_fields.attr(b, "_got_focus_called") and not a.HasFocus()
    assert after["python_calls"] == before["python_calls"]
    assert after["focus_hook"] == before["focus_hook"]
    assert _h.aitree_focus_capture_count() == 0


def test_flagged_hooks_make_one_op_each_in_order():
    log = []
    on = [True]
    a, b = _leaf(_Hooks("a", log), "a"), _leaf(_Hooks("b", log), "b")
    root = _switch(on, a, b)
    ai_driver.tick_ai(root, 0.0)
    assert log == [("GotFocus", "a")]
    before = _ops()
    on[0] = False
    ai_driver.tick_ai(root, 1.0)
    assert log[1:] == [("LostFocus", "a"), ("GotFocus", "b")]
    assert _ops() - before == 2
    assert not a.HasFocus() and not ai_fields.attr(a, "_got_focus_called")
    assert _h.aitree_focus_capture_count() == 0


@pytest.mark.parametrize("where", ["class", "base", "instance"])
def test_a_got_focus_added_after_construction_is_called(where):
    """B1's rule for the focus flags: the flag was decided with no
    GotFocus; one patched onto the class or a base afterwards, or set on
    the instance itself, is called at the next arrival."""
    log = []

    class Base(_Bare):
        pass

    class Script(Base):
        pass

    inst = Script()
    on = [False]
    leaf = _leaf(inst, "leaf")
    root = _switch(on, _leaf(_Bare(), "other"), leaf)
    ai_driver.tick_ai(root, 0.0)            # leaf arrives: nothing to call
    on[0] = True
    ai_driver.tick_ai(root, 1.0)            # leaf departs
    hook = lambda *_a: log.append("got")   # noqa: E731
    if where == "class":
        Script.GotFocus = hook
    elif where == "base":
        Base.GotFocus = hook
    else:
        inst.GotFocus = hook
    on[0] = False
    ai_driver.tick_ai(root, 2.0)            # leaf arrives again
    assert log == ["got"]


@pytest.mark.parametrize("where", ["class", "base", "instance"])
def test_a_lost_focus_added_after_construction_is_called(where):
    log = []

    class Base(_Bare):
        pass

    class Script(Base):
        pass

    inst = Script()
    on = [True]
    leaf = _leaf(inst, "leaf")
    root = _switch(on, leaf, _leaf(_Bare(), "other"))
    ai_driver.tick_ai(root, 0.0)
    hook = lambda *_a: log.append("lost")  # noqa: E731
    if where == "class":
        Script.LostFocus = hook
    elif where == "base":
        Base.LostFocus = hook
    else:
        inst.LostFocus = hook
    on[0] = False
    ai_driver.tick_ai(root, 1.0)
    assert log == ["lost"]
    assert not leaf.HasFocus() and not ai_fields.attr(leaf, "_got_focus_called")


def test_a_got_focus_patched_between_the_queue_and_the_flush_is_called():
    """The leaf is queued with no GotFocus; its own Update (later in the
    same walk) patches one onto the class: Python's flush looked GotFocus
    up then, so it is called."""
    log = []

    class Script(_Bare):
        def Update(self):
            type(self).GotFocus = lambda s: log.append("got")
            return US_ACTIVE

    ai_driver.tick_ai(_leaf(Script(), "leaf"), 0.0)
    assert log == ["got"]


def test_got_focus_runs_on_the_instance_captured_at_the_queue():
    log = []
    holder = {}

    class First(_Hooks):
        def Update(self):
            ai_fields.set(holder["leaf"], "_script_instance", _Hooks("second", log))
            return US_ACTIVE

    leaf = _leaf(First("first", log), "leaf")
    holder["leaf"] = leaf
    ai_driver.tick_ai(leaf, 0.0)
    assert log == [("GotFocus", "first")]
    assert _h.aitree_focus_capture_count() == 0


def test_a_captured_instance_lives_until_the_flush_is_done():
    """Python's pending list held each queued instance until the flush
    returned: one with no hook, rebound away mid-walk, is finalised after
    the flush's GotFocus calls, not at the rebind (our design keeps every
    captured instance, hook or not)."""
    log = []
    holder = {}

    class Dropped(_Bare):
        def Update(self):
            ai_fields.set(holder["leaf"], "_script_instance", _Bare())  # its last holder
            return US_ACTIVE

        def __del__(self):
            log.append("del")

    class Pre:
        def Update(self, dEndTime):
            return PS_NORMAL

        def GotFocus(self):
            log.append("got pre")

    pre = PreprocessingAI(None, "pre")
    ai_fields.set(pre, "_preprocessing_instance", Pre())
    ai_fields.set(pre, "_preprocessing_method", "Update")
    leaf = _leaf(Dropped(), "leaf")
    holder["leaf"] = leaf
    pre.SetContainedAI(leaf)
    ai_driver.tick_ai(pre, 0.0)
    assert log == ["got pre", "del"], log
    assert _h.aitree_focus_capture_count() == 0


def test_a_rollback_releases_the_cut_captures():
    """A PriorityList child that ends not active rolls back the GotFocus it
    queued (`del _pending_got_focus[n:]`): never called, nothing kept."""
    log = []

    class Ends(_Hooks):
        def Update(self):
            return ai_driver.US_DONE

    ends = _leaf(Ends("ends", log), "ends")
    root = PriorityListAI_Create(None, "root")
    root.AddAI(ends, 0)
    root.AddAI(_leaf(_Hooks("next", log), "next"), 1)
    before = _ops()
    ai_driver.tick_ai(root, 0.0)
    assert ai_fields.attr(ends, "_status") == ai_driver.US_DONE
    assert ("GotFocus", "ends") not in log
    assert not ai_fields.attr(ends, "_got_focus_called")
    assert _h.aitree_focus_capture_count() == 0
    ai_driver.tick_ai(root, 1.0)
    assert ("GotFocus", "ends") not in log
    assert _ops() - before == log.count(("GotFocus", "next"))
    assert _h.aitree_focus_capture_count() == 0


class _Probe:
    def __init__(self, log):
        self.log = log

    def GotFocus(self):
        self.log.append("got")

    def LostFocus(self):
        self.log.append("lost")


class _PlainCarrier(PlainAI):
    """A PlainAI carrying `_preprocessing_instance` as a plain instance
    attribute (its class declares no such field)."""


class _PreCarrier(PreprocessingAI):
    """A PreprocessingAI carrying `_script_instance` as a plain instance
    attribute (its class declares no such field)."""


class _PreScript:
    def Update(self, dEndTime):
        return PS_NORMAL


# Ruling OVR-1 (Mark's option A): a node's focus instance is its record's
# (`_script_instance` on a PlainAI, `_preprocessing_instance` on a
# PreprocessingAI); a plain instance attribute or a class attribute of a
# focus field's name on a node class that declares no such field is never
# consulted by the walk (it was the Python path: B2's "a node the rows cannot
# describe").

def test_a_plain_attribute_script_instance_on_a_preprocessing_node_is_not_seen():
    log = []
    on = [True]
    carrier = _PreCarrier(None, "carrier")
    ai_fields.set(carrier, "_preprocessing_instance", _PreScript())
    ai_fields.set(carrier, "_preprocessing_method", "Update")
    carrier.__dict__["_script_instance"] = _Probe(log)  # owned-guard: a plain attribute (B2)
    carrier.SetContainedAI(_leaf(_Bare(), "inner"))
    root = _switch(on, carrier, _leaf(_Bare(), "other"))
    ai_driver.tick_ai(root, 0.0)
    assert carrier.HasFocus()            # the walk did focus the node
    on[0] = False
    ai_driver.tick_ai(root, 1.0)
    assert not carrier.HasFocus()
    assert log == []
    assert _h.aitree_focus_capture_count() == 0


def test_a_plain_attribute_preprocessing_instance_on_a_plain_node_is_not_seen():
    log = []
    carrier = _PlainCarrier(None, "carrier")
    carrier.__dict__["_preprocessing_instance"] = _Probe(log)  # owned-guard: a plain attribute (B2)
    ai_driver.tick_ai(carrier, 0.0)
    assert carrier.HasFocus()
    assert log == []
    assert _h.aitree_focus_capture_count() == 0


def test_a_class_level_preprocessing_instance_on_a_plain_node_is_not_seen():
    log = []

    class Carrier(PlainAI):
        _preprocessing_instance = _Probe(log)

    carrier = Carrier(None, "carrier")
    ai_driver.tick_ai(carrier, 0.0)
    assert carrier.HasFocus()
    assert log == []


def test_a_focus_field_on_a_node_of_neither_focus_kind_is_not_seen():
    """A ConditionalAI (neither PlainAI nor PreprocessingAI: the rows send
    its focus question to the Python path) whose class carries a
    `_preprocessing_instance` attribute and whose own dict a
    `_script_instance`: neither is its focus instance (its record has
    none; Ruling OVR-1)."""
    log = []

    class Carrier(ConditionalAI):
        _preprocessing_instance = _Probe(log)

    gate = Carrier(None, "carrier")
    gate.__dict__["_script_instance"] = _Probe(log)  # owned-guard: a plain attribute (OVR-1)
    cond = TGCondition()
    cond.SetStatus(1)
    gate.AddCondition(cond)
    gate.SetContainedAI(_leaf(_Bare(), "inner"))
    ai_driver.tick_ai(gate, 0.0)
    ai_driver._dispatch_lost_focus(gate)
    assert log == []
    assert _h.aitree_focus_capture_count() == 0


# ── `_dispatch_lost_focus` (ships._deactivate_ai_tree's) ─────────────────────

def test_dispatch_lost_focus_calls_the_hook_and_clears_the_latches():
    log = []
    leaf = _leaf(_Hooks("leaf", log), "leaf")
    ai_driver.tick_ai(leaf, 0.0)
    assert leaf.HasFocus() and ai_fields.attr(leaf, "_got_focus_called")
    before = _ops()
    ai_driver._dispatch_lost_focus(leaf)
    assert log == [("GotFocus", "leaf"), ("LostFocus", "leaf")]
    assert _ops() - before == 1
    assert not leaf.HasFocus() and not ai_fields.attr(leaf, "_got_focus_called")


def test_dispatch_lost_focus_with_no_hook_makes_no_op():
    leaf = _leaf(_Bare(), "leaf")
    ai_driver.tick_ai(leaf, 0.0)
    before = _ops()
    ai_driver._dispatch_lost_focus(leaf)
    assert _ops() == before
    assert not leaf.HasFocus() and not ai_fields.attr(leaf, "_got_focus_called")


def test_dispatch_lost_focus_off_the_main_thread_is_refused(monkeypatch):
    """AB-2 (C runtime phase 2 Task 17): refused FIRST off the main thread
    (RuntimeError): no LostFocus, the latches untouched (the descriptors
    used to queue them)."""
    import threading
    from engine.appc import native_combat as nc
    log = []
    leaf = _leaf(_Hooks("leaf", log), "leaf")
    ai_driver.tick_ai(leaf, 0.0)
    del log[:]
    fid = nc._fid("ain_has_focus")
    code = nc._push_code("PUSH_INT")
    main_thread.name_main(monkeypatch, threading.get_ident() + 1)
    with pytest.raises(RuntimeError, match="main thread"):
        ai_driver._dispatch_lost_focus(leaf)
    assert log == []
    monkeypatch.undo()
    nc.drain()
    assert _h.combat_get_scalar(handle_of(leaf), fid, code) == 1
    assert leaf.HasFocus()


def test_dispatch_lost_focus_refuses_a_rowless_node():
    class NotANode:
        pass

    with pytest.raises(TypeError, match="no AiNode row"):
        ai_driver._dispatch_lost_focus(NotANode())


def test_the_rowless_detach_departs_through_the_c_body_not_the_patch(
        monkeypatch):
    """Option A (Ruling OVR-1; fix round 2 F4f): the detach of a root with
    no AiNode row (``detach_by_attributes``) departs a focused node through
    the C focus body directly, so a patch of ``ai_driver._dispatch_lost_focus``
    is not called by it; a Python caller of the name reaches the patch."""
    log = []
    leaf = _leaf(_Hooks("leaf", log), "leaf")
    ai_driver.tick_ai(leaf, 0.0)
    assert leaf.HasFocus()
    patched = []
    monkeypatch.setattr(ai_driver, "_dispatch_lost_focus", patched.append)

    class RowlessRoot:
        def GetAllAIsInTree(self):
            return [leaf]
    _h.aitree_deactivate_tree(RowlessRoot())
    assert patched == []
    assert log == [("GotFocus", "leaf"), ("LostFocus", "leaf")]
    assert not leaf.HasFocus() and not ai_fields.attr(leaf, "_got_focus_called")
    ai_driver._dispatch_lost_focus(leaf)
    assert patched == [leaf]


# ── A class change and an instance override together (regression guards) ──
# On an SDK focus instance both reach the Python path on the FIRST ask (the
# own attribute is checked before the class; Ruling OVR-1 retired the
# refresh); on a node neither is consulted (Ruling OVR-1).

def test_a_class_patch_and_an_instance_node_hook_on_the_same_edge(
        monkeypatch):
    """The class's hook is patched AND the node's own dict overrides it:
    the walk calls neither (Ruling OVR-1); the C hook of the kind runs."""
    seen = []
    gate = ConditionalAI_Create(None, "gate")
    gate.SetEvaluationFunction(lambda *_s: US_ACTIVE)
    gate.AddCondition(TGCondition())
    gate.SetContainedAI(_leaf(_Bare(), "leaf"))
    monkeypatch.setattr(ConditionalAI, "_on_activated",
                        lambda self: seen.append("class"))
    gate._on_activated = lambda: seen.append("instance")
    ai_driver.tick_ai(gate, 0.0)
    assert seen == []
    assert gate.GetConditions()[0].IsActive() == 1


def test_a_class_patch_and_an_instance_focus_hook_on_the_same_edge():
    seen = []

    class Script(_Bare):
        pass

    inst = Script()
    leaf = _leaf(inst, "leaf")
    Script.GotFocus = lambda self: seen.append("class got")
    Script.LostFocus = lambda self: seen.append("class lost")
    inst.GotFocus = lambda: seen.append("instance got")
    inst.LostFocus = lambda: seen.append("instance lost")
    ai_driver.tick_ai(leaf, 0.0)
    ai_driver._dispatch_lost_focus(leaf)
    assert seen == ["instance got", "instance lost"]


def test_the_base_class_hooks_are_untouched():
    """No test above leaves a patch on a stock class."""
    assert "GotFocus" not in vars(ArtificialIntelligence)
    assert "GotFocus" not in vars(PlainAI)
