"""AI nodes and conditions get mirror rows (native App layer Stage 5c Task 1;
spec docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
R1, R3, R4, R13; plan rulings P4, P5, P13; pre-flight rulings PF5, PF7).

Nothing moves yet: every node and condition registers a row of its own kind
as the first statement of its constructor, the row records the node's
handler kind and stock-class bits (P5), and a host-side table maps a row's
handle back to its live object (R4). Since Stage 7a the walk's five entries
no longer make the mirror live (P13 retired): before configure() a node has
no row, so an entry given one raises (R3) and the roster has nothing to
walk.

Helpers shared with Tasks 2-8: slot(o) is the row handle, read(o, key) a
field of its row, ids(o, key) an Ids field of it, live(h) whether a handle
names a live row, fid(key) a field id.
"""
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


def slot(o) -> int:
    return o.__dict__["_nslot"]


def read(o, key):
    return _h.combat_dump(slot(o))[key]


def ids(o, key):
    return read(o, key)


def live(h) -> bool:
    return native_combat._live(h)


fid = native_combat._fid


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
    assert h >> 60 == native_combat._kind("AiNode")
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
    for c in (TGCondition(), ConditionScript()):
        h = slot(c)
        assert h >> 60 == native_combat._kind("Condition")
        assert _h.aitree_object_of(h) is c
        # Its fields are a condition's own (Task 3: the status, P14).
        assert _h.combat_dump(h) == {"cond_status": 0, "cond_status_exact": 1}


def test_the_kinds_are_named_in_order():
    assert _h.combat_kinds() == {
        "Object": 0, "Subsystem": 1, "Property": 2, "Set": 3, "Profile": 4,
        "Ammo": 5, "AiNode": 6, "Condition": 7}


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
    from engine.appc.subsystems import ShipSubsystem
    sub = ShipSubsystem("probe")
    with pytest.raises(ValueError):
        _h.aitree_object_of(slot(sub))
    with pytest.raises(ValueError):
        _h.aitree_bind_row(slot(sub), sub)


def test_a_live_row_whose_object_is_gone_raises_runtime_error():
    n = PlainAI()
    h = slot(n)
    del n
    gc.collect()                # the finaliser recorded the free; no drain
    with pytest.raises(RuntimeError,
                       match="aitree: row %d is live but its object is gone"
                       % h):
        _h.aitree_object_of(h)


def test_forget_rows_drops_every_ai_row_and_the_object_table():
    n = PlainAI()
    c = TGCondition()
    h, hc = slot(n), slot(c)
    native_combat.forget_rows()
    _h.combat_clear()
    assert "_nslot" not in n.__dict__ and "_nslot" not in c.__dict__
    with pytest.raises(ValueError):
        _h.aitree_object_of(h)
    with pytest.raises(ValueError):
        _h.aitree_object_of(hc)


def test_rows_clear_empties_the_object_table():
    n = PlainAI()
    h = slot(n)
    _h.aitree_rows_clear()
    assert live(h)              # the row is the mirror's: still live
    with pytest.raises(ValueError):
        _h.aitree_object_of(h)


def test_a_node_built_before_configure_has_its_kind_after_it():   # PF5
    native_combat._unconfigure()
    n = SequenceAI()
    b = BuilderAI()
    assert "_nslot" not in n.__dict__       # deferred (Stage 7a D1)
    native_combat.configure({})
    assert _h.aitree_object_of(slot(n)) is n
    assert read(n, "ain_kind") == 3
    assert read(b, "ain_kind") == 7
    assert read(b, "ain_isa") == (1 << 5) | (1 << 6)


@pytest.mark.parametrize("entry", ["tick", "run_tick", "refresh", "eval"])
def test_a_walk_entry_before_configure_raises_on_its_rowless_node(entry):
    """Stage 7a (spec §2.4; our design): the walk entries no longer make the
    mirror live. Before configure() a node has no row (deferred, D1), so the
    walk refuses it loudly (R3) and the mirror stays unconfigured."""
    native_combat._unconfigure()
    with pytest.raises(TypeError, match="no AiNode row"):
        call_entry(entry)
    assert native_combat._enabled is False


def test_lost_focus_before_configure_takes_the_rowless_dict_path():
    """`_dispatch_lost_focus` walks nothing: on a row-less node (here, one
    built before configure()) it writes the focus latches through the
    descriptors, into the dict, as for any row-less node, and the mirror
    stays unconfigured (Stage 7a)."""
    native_combat._unconfigure()
    n = PlainAI()
    n._has_focus = True
    _h.aitree_run("_dispatch_lost_focus", ai_driver.__dict__, n)
    assert n.__dict__["_has_focus"] is False   # owned-guard: no row yet
    assert n.__dict__["_got_focus_called"] is False   # owned-guard: no row yet
    assert native_combat._enabled is False


def test_tick_all_before_configure_walks_nothing():
    """The roster walks rows; before configure() no node has one, so a
    walk is impossible: nothing is walked and the mirror stays
    unconfigured (Stage 7a)."""
    native_combat._unconfigure()
    n = PlainAI()
    assert "_nslot" not in n.__dict__
    walks = _h.aitree_walk_counts()[0]
    call_entry("tick_all")
    assert _h.aitree_walk_counts()[0] == walks
    assert native_combat._enabled is False


class _TruthyFlag:
    """A `_enabled` that is truthy but not exactly True."""

    def __bool__(self):
        return True


def test_the_walk_goes_by_handle_whatever_the_mirror_flag_holds(monkeypatch):
    """Stage 7a (spec §2.4; our design): a node has `_nslot` only while its
    row is pushed (D1), so the walk's owned-field access tests no mirror
    flag: a `_enabled` that is not exactly True still reads and writes the
    rows by handle, never through the descriptors."""
    from tests.unit.test_ai_node_owned_fields import (_owned_counts,
                                                      _stock_tree)
    root, _pre, _seq, leaf = _stock_tree()
    monkeypatch.setattr(native_combat, "_enabled", _TruthyFlag())
    before = _owned_counts()
    for t in range(4):
        ai_driver.tick_ai(root, t * 1.0)
    after = _owned_counts()
    delta = {k: after[k] - before[k] for k in after}
    assert delta["row_reads"] > 0 and delta["row_writes"] > 0, delta
    assert delta["generic_reads"] == 0 and delta["generic_writes"] == 0, delta
    assert leaf._script_instance.updates == 4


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
    assert n2.GetName() == "N" and n2._status == n._status
    assert not any(k.endswith("_keep") for k in n2.__dict__)


def test_pickle_round_trip_of_a_condition():
    c = TGCondition()
    c._status = 1
    c2 = pickle.loads(pickle.dumps(c))
    assert slot(c2) != slot(c)
    assert slot(c2) >> 60 == native_combat._kind("Condition")
    assert c2._status == 1


def test_reduce_state_drops_the_slot_and_the_keeps():
    n = PlainAI(None, "N")
    n.__dict__["_probe_keep"] = object()
    _fn, _args, state = n.__reduce_ex__(2)
    assert "_nslot" not in state
    assert not any(k.endswith("_keep") for k in state)
    assert state["_name"] == "N"
