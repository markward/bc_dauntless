"""AI nodes and conditions get mirror rows (native App layer Stage 5c Task 1;
spec docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
R1, R3, R4, R13; plan rulings P4, P5, P13; pre-flight rulings PF5, PF7).

Nothing moves yet: every node and condition registers a row of its own kind
as the first statement of its constructor, the row records the node's
handler kind and stock-class bits (P5), and a host-side table maps a row's
handle back to its live object (R4). Since Stage 7a the walk's five entries
no longer make the mirror live (P13 retired): before configure() each
raises the native entries' shared "configure() has not run" error, before
it walks or writes anything.

Helpers shared with Tasks 2-8: slot(o) is the row handle, read(o, key) a
field of its row, ids(o, key) an Ids field of it, live(h) whether a handle
names a live row. (fid(key), a field id, went with the field ids: T20 slice
20-G5b.)
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import pickle
import threading

import pytest

import _dauntless_host as _h

from engine.appc import ai_driver
from engine.appc import native_combat
from engine.appc.ai import (BuilderAI, ConditionalAI, ConditionScript,
                            PlainAI, PreprocessingAI, PriorityListAI,
                            RandomAI, SequenceAI, TGCondition)
from tests.helpers import ai_fields


def slot(o) -> int:
    return handle_of(o)


def read(o, key):
    return _h.combat_dump(slot(o))[key]


def ids(o, key):
    return read(o, key)


def live(h) -> bool:
    from tests.helpers import row_read
    return row_read.live(h)


CLASSES = [(PlainAI, 1), (PriorityListAI, 2), (SequenceAI, 3),
           (RandomAI, 4), (ConditionalAI, 5), (PreprocessingAI, 6),
           (BuilderAI, 7)]


class _Inst:
    """A preprocessor script instance: SetPreprocessingMethod binds its
    pCodeAI to the node, so node and instance form a cycle."""

    def Update(self, dt):
        return 0


def _pending_handles() -> list:
    return [h for h, _slot in native_combat.pending_frees()]


def slot_of_freed_node() -> int:
    """A PlainAI's handle after its row is freed: the next AiNode row
    registered reuses its index (the free list is last in, first out)."""
    native_combat.drain()
    n = PlainAI()
    h = slot(n)
    del n
    gc.collect()
    native_combat.drain()
    assert not live(h)
    return h


def call_entry(entry) -> None:
    """Call one of the walk's five entries."""
    g = ai_driver.__dict__
    if entry == "tick":
        _h.aitree_tick(PlainAI(), 0.0, g)
    elif entry == "tick_all":
        _h.aitree_tick_all(0.0, g)
    elif entry == "run_tick":
        _h.aitree_run("_tick_plain", g, PlainAI(), 0.0)
    elif entry == "refresh":
        _h.aitree_refresh_conditional(ConditionalAI(), g)
    elif entry == "eval":
        _h.aitree_eval_conditional(ConditionalAI(), None, (), g)
    else:
        raise AssertionError(entry)


def run_in_thread(fn):
    """fn() on another thread; the exception it raised, or None."""
    out = []

    def body():
        try:
            fn()
        except BaseException as e:      # noqa: BLE001 - handed back
            out.append(e)
        else:
            out.append(None)
    t = threading.Thread(target=body)
    t.start()
    t.join()
    return out[0]


@pytest.mark.parametrize("cls,kind", CLASSES)
def test_every_node_has_an_ainode_row_with_its_kind(cls, kind):
    n = cls()
    h = slot(n)
    assert h >> native_combat._KIND_SHIFT == native_combat._kind("AiNode")
    assert read(n, "ain_kind") == kind
    assert _h.aitree_object_of(h) is n


@pytest.mark.parametrize("cls,kind", CLASSES)
def test_ain_isa_carries_exactly_the_stock_classes_subclassed(cls, kind):
    isa = read(cls(), "ain_isa")
    want = 0
    for other, k in CLASSES:
        if issubclass(cls, other):
            want |= 1 << (k - 1)
    assert isa == want


def test_builder_isa_carries_the_preprocessing_bit():
    isa = read(BuilderAI(), "ain_isa")
    assert isa & (1 << 5) and isa & (1 << 6)


def test_kind_of_answers_by_type_in_the_walk_order():
    for cls, kind in CLASSES:
        assert _h.aitree_kind_of(cls) == kind

    class Foreign:
        pass
    assert _h.aitree_kind_of(Foreign) == 0
    with pytest.raises(TypeError):
        _h.aitree_kind_of(PlainAI())


def test_conditions_have_a_condition_row():
    for c, hook in ((TGCondition(), 0), (ConditionScript(), 1)):
        h = slot(c)
        assert h >> native_combat._KIND_SHIFT == native_combat._kind("Condition")
        assert _h.aitree_object_of(h) is c
        # Its fields are a condition's own (Task 3: the status; Stage 7c
        # Task 3 deleted P14's exact flag: the row OWNS an int status;
        # Stage 9+10 Task A2: the hook, `_active` and the script instance
        # with its Activate / Deactivate flags; Task A3: the hook decided
        # by the type's row plan, TGCondition's 0, ConditionScript's 1).
        assert _h.combat_dump(h) == {
            "cond_status": 0, "cond_hook": hook, "cond_active": 0,
            "cond_inst_set": 0, "cond_inst_addr": 0,
            "cond_inst_activate": 0, "cond_inst_deactivate": 0}


def test_the_kinds_are_named_in_order():
    assert _h.combat_kinds() == {
        "Object": 0, "Subsystem": 1, "Property": 2, "Set": 3, "Profile": 4,
        "Ammo": 5, "AiNode": 6, "Condition": 7,
        # C runtime phase 2 Task 5: named, no table yet (Tasks 11, 12).
        "Torpedo": 8, "Chunk": 9}


def test_a_row_is_freed_at_the_drain_after_its_object_dies():
    n = PlainAI()
    h = slot(n)
    del n
    gc.collect()
    assert h in _pending_handles()
    assert live(h)              # pending: the drain frees it
    native_combat.drain()
    assert not live(h)


def test_a_cyclic_tree_frees_its_rows_at_the_next_drain():
    pre = PreprocessingAI()
    inst = _Inst()
    pre.SetPreprocessingMethod(inst, "Update")
    assert inst.pCodeAI is pre
    h = slot(pre)
    del pre, inst
    gc.collect()
    assert h in _pending_handles()
    native_combat.drain()
    assert not live(h)


def test_a_freed_slot_is_reused_with_a_new_generation():
    h1 = slot_of_freed_node()
    h2 = slot(PlainAI())
    assert (h2 & 0xFFFFFFFF) == (h1 & 0xFFFFFFFF) and h2 != h1
    with pytest.raises(ValueError):
        _h.aitree_object_of(h1)
    with pytest.raises(ValueError):
        _h.combat_dump(h1)


def test_object_of_raises_for_a_handle_of_another_kind():
    """Stage 7e Task 3: the AI walk shares THE ROW OBJECT TABLE with every
    kind, so a Subsystem row IS in it; aitree_object_of still refuses its
    handle (the AI-kind check, not a missing entry)."""
    from engine.appc.subsystems import ShipSubsystem
    sub = ShipSubsystem("probe")
    assert _h.combat_row_object(slot(sub)) is sub
    with pytest.raises(ValueError):
        _h.aitree_object_of(slot(sub))


def test_a_live_row_whose_object_is_gone_raises_runtime_error():
    n = PlainAI()
    h = slot(n)
    del n
    gc.collect()                # the row token recorded the free; no drain
    with pytest.raises(RuntimeError,
                       match="aitree: row %d is live but its object is gone"
                       % h):
        _h.aitree_object_of(h)


def test_forget_rows_keeps_every_ai_record():
    """C runtime phase 2 Task 17: a node's or condition's record is a native
    object its shadow owns, not a mirror row: the per-test reset
    (forget_rows, combat_clear) keeps it, its handle and its table entry,
    as it keeps a property template's (Task 7)."""
    n = PlainAI()
    c = TGCondition()
    h, hc = slot(n), slot(c)
    native_combat.forget_rows()
    _h.combat_clear()
    assert handle_of(n) == h and handle_of(c) == hc
    assert _h.aitree_object_of(h) is n
    assert _h.aitree_object_of(hc) is c


def test_rows_clear_keeps_the_ai_entries():
    """The AI table is THE ROW OBJECT TABLE (Stage 7e Task 3): its own bind
    and clear bindings are gone; combat_rows_clear (forget_rows) empties the
    one table but an AI record's entry (C runtime phase 2 Task 17)."""
    assert not hasattr(_h, "aitree_bind_row")
    assert not hasattr(_h, "aitree_rows_clear")
    n = PlainAI()
    h = slot(n)
    _h.combat_rows_clear()
    assert live(h)
    assert _h.combat_row_object(h) is n
    assert _h.aitree_object_of(h) is n


def test_a_node_built_before_configure_has_its_record_at_once():   # PF5
    """C runtime phase 2 Task 17: the record is the node's from its C
    __init__, configured mirror or not (Stage 7a's deferral is gone)."""
    native_combat._unconfigure()
    n = SequenceAI()
    b = BuilderAI()
    assert handle_of(n) is not None and handle_of(b) is not None
    native_combat.configure({})
    assert _h.aitree_object_of(slot(n)) is n
    assert read(n, "ain_kind") == 3
    assert read(b, "ain_kind") == 7
    assert read(b, "ain_isa") == (1 << 5) | (1 << 6)


NOT_CONFIGURED = r"configure\(\) has not run"


def call_lost_focus() -> None:
    n = PlainAI()
    ai_fields.set(n, "_has_focus", True)
    _h.aitree_run("_dispatch_lost_focus", ai_driver.__dict__, n)


ENTRIES = ["tick", "tick_all", "run_tick", "refresh", "eval", "lost_focus"]


def _call(entry) -> None:
    if entry == "lost_focus":
        call_lost_focus()
    else:
        call_entry(entry)


@pytest.mark.parametrize("entry", ENTRIES)
def test_a_walk_entry_before_configure_raises_naming_configure(entry):
    """Stage 7a (spec §2.4; our design; Task 5, review L3): the walk entries
    make nothing live. Before configure() each raises the native entries'
    shared RuntimeError naming configure() (aitree require_configured, the
    text of native_combat._require_live), before it walks anything or
    writes a latch, and the mirror stays unconfigured."""
    native_combat._unconfigure()
    walks = _h.aitree_walk_counts()[0]
    with pytest.raises(RuntimeError, match=NOT_CONFIGURED):
        _call(entry)
    assert _h.aitree_walk_counts()[0] == walks
    assert native_combat._enabled is False


class _TruthyFlag:
    """A `_enabled` that is truthy but not exactly True."""

    def __bool__(self):
        return True


@pytest.mark.parametrize("entry", ENTRIES)
def test_a_truthy_flag_that_is_not_true_is_not_configured(entry,
                                                          monkeypatch):
    """The walk tests the flag as the K1 session and _require_live do:
    only exactly True is configured."""
    native_combat._unconfigure()
    monkeypatch.setattr(native_combat, "_enabled", _TruthyFlag())
    with pytest.raises(RuntimeError, match=NOT_CONFIGURED):
        _call(entry)


def test_a_node_built_off_the_main_thread_raises():              # Review Focus 3
    err = run_in_thread(PlainAI)
    assert type(err) is RuntimeError and "PlainAI" in str(err)
    err = run_in_thread(TGCondition)
    assert type(err) is RuntimeError and "TGCondition" in str(err)


def test_pickle_round_trip_registers_a_fresh_row():
    n = PlainAI(None, "N")
    n2 = pickle.loads(pickle.dumps(n))
    assert type(n2) is PlainAI
    assert slot(n2) != slot(n)
    assert _h.aitree_object_of(slot(n2)) is n2
    assert read(n2, "ain_kind") == 1
    assert n2.GetName() == "N" and ai_fields.attr(n2, "_status") == ai_fields.attr(n, "_status")
    assert not any(k.endswith("_keep") for k in n2.__dict__)


def test_pickle_round_trip_of_a_condition():
    c = TGCondition()
    ai_fields.set(c, "_status", 1)
    c2 = pickle.loads(pickle.dumps(c))
    assert slot(c2) != slot(c)
    assert slot(c2) >> native_combat._KIND_SHIFT == native_combat._kind("Condition")
    assert ai_fields.attr(c2, "_status") == 1


def test_reduce_state_drops_the_slot_and_the_keeps():
    n = PlainAI(None, "N")
    n.__dict__["_probe_keep"] = object()
    _fn, _args, state = n.__reduce_ex__(2)
    assert "_nslot" not in state and "_nrow" not in state
    assert not any(k.endswith("_keep") for k in state)
    assert state["_name"] == "N"
