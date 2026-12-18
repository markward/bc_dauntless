"""The AI node and condition id lookups (native App layer Stage 9+10 Task
B6; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§5 "B-registries").

``ArtificialIntelligence_GetAIByID`` (SDK AI/Preprocessors.py:1386, 1405),
``condition_script_by_id`` (a condition's external functions, CodeID) and
``TGObject_GetTGObjectPtr`` for a condition (E2M0.py:156) answer from a
native id -> row handle map read through THE ROW OBJECT TABLE (7e), not
from Python dictionaries of weak references. The counters stay Python
(``ArtificialIntelligence._next_id``, ``ids._counter``: tests/helpers/
sdk_ai_world.retire_previous_side swaps the latter).

The contract (SDK-observable, unchanged): an object is found while it
lives and None once it is dead, at the same moment as a weak reference
dies -- at refcount zero, or when the collector clears an unreachable
cycle (before its finalisers run). Our design: the map holds no Python
object and is emptied with the rows it names.
"""
import _dauntless_host as _h
from tests.helpers import obj_ids  # noqa: E402
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import pickle

import pytest

import App
from engine.appc import ai
from engine.appc import native_combat as nc
from engine.core import ids


@pytest.fixture(autouse=True)
def _drained():
    gc.collect()
    nc.drain()
    yield
    gc.collect()
    nc.drain()


def _cond_script():
    return ai.ConditionScript_Create(
        "Conditions.ConditionFlagSet", "ConditionFlagSet", {}, "x")


# -- found while alive, None once dead --------------------------------------

def test_an_ai_node_is_found_by_id_until_its_last_reference_goes():
    node = ai.PlainAI_Create(None, "N")
    nid = node.GetID()
    assert App.ArtificialIntelligence_GetAIByID(nid) is node
    assert App.ArtificialIntelligence_GetAIByID(float(nid)) is node   # int()
    del node
    assert App.ArtificialIntelligence_GetAIByID(nid) is None


def test_a_condition_is_found_by_both_lookups_until_it_dies():
    cs = _cond_script()
    cid = cs.GetObjID()
    assert _h.condition_script_by_id(cid) is cs
    assert App.TGObject_GetTGObjectPtr(cid) is cs
    del cs
    assert _h.condition_script_by_id(cid) is None
    assert App.TGObject_GetTGObjectPtr(cid) is None


def test_a_plain_condition_is_found_by_object_id_not_as_a_script():
    c = ai.TGCondition()
    assert App.TGObject_GetTGObjectPtr(c.GetObjID()) is c
    assert _h.condition_script_by_id(c.GetObjID()) is None


def test_an_unknown_id_is_none():
    assert App.ArtificialIntelligence_GetAIByID(987654321) is None
    assert _h.condition_script_by_id(987654321) is None
    assert App.ArtificialIntelligence_GetAIByID(2 ** 80) is None
    assert _h.condition_script_by_id(2 ** 80) is None


def test_a_dead_cycle_is_found_until_the_collector_clears_it():
    """Unreachable but uncollected: still found (a weak reference lives
    until the collection). The collector clears it BEFORE the finalisers:
    a finaliser looking itself up finds None."""
    seen = []

    class _Node(ai.PlainAI):
        def __del__(self):
            seen.append(App.ArtificialIntelligence_GetAIByID(self.GetID()))

    class _Cond(ai.TGCondition):
        def __del__(self):
            seen.append(App.TGObject_GetTGObjectPtr(self.GetObjID()))

    was = gc.isenabled()
    gc.disable()
    try:
        node, cond = _Node(None, "N"), _Cond()
        node.cycle, cond.cycle = node, cond
        nid, cid = node.GetID(), cond.GetObjID()
        del node, cond
        assert App.ArtificialIntelligence_GetAIByID(nid) is not None
        assert App.TGObject_GetTGObjectPtr(cid) is not None
        gc.collect()
    finally:
        if was:
            gc.enable()
    assert seen == [None, None]
    assert App.ArtificialIntelligence_GetAIByID(nid) is None
    assert App.TGObject_GetTGObjectPtr(cid) is None


def test_a_refcount_death_still_finds_itself_in_its_finaliser():
    """At refcount zero the finaliser runs before the weak references are
    cleared (CPython subtype_dealloc): the lookup still answers the object."""
    seen = []

    class _Node(ai.PlainAI):
        def __del__(self):
            seen.append(App.ArtificialIntelligence_GetAIByID(self.GetID())
                        is self)

    node = _Node(None, "N")
    nid = node.GetID()
    del node
    assert seen == [True]
    assert App.ArtificialIntelligence_GetAIByID(nid) is None


def test_an_object_resurrected_by_its_finaliser_is_still_found():
    """B6 review L3: `__del__` storing the object again (resurrection): the
    weak references were never cleared (the finaliser runs first), so the
    lookups answer it after its finaliser as before, and None once it dies
    for good (a finaliser runs once: the second death clears them)."""
    kept = []

    class _Node(ai.PlainAI):
        def __del__(self):
            kept.append(self)

    class _Cond(ai.TGCondition):
        def __del__(self):
            kept.append(self)

    node, cond = _Node(None, "N"), _Cond()
    nid, cid = node.GetID(), cond.GetObjID()
    del node, cond
    assert len(kept) == 2
    assert App.ArtificialIntelligence_GetAIByID(nid) is kept[0]
    assert App.TGObject_GetTGObjectPtr(cid) is kept[1]
    del kept[:]
    assert App.ArtificialIntelligence_GetAIByID(nid) is None
    assert App.TGObject_GetTGObjectPtr(cid) is None


def test_an_object_built_before_configure_is_found_at_once():
    """C runtime phase 2 Task 17 (replaces A+B review M-2's deferred row):
    an AI node or condition IS its native record, allocated by its C
    __init__, so one built before configure() (only tests:
    `_unconfigure`) has its record and its id entries at once, and keeps
    them through configure(), with no counter advanced by it."""
    from engine.appc import native_combat
    native_combat._unconfigure()
    try:
        node, cond = ai.PlainAI_Create(None, "N"), ai.TGCondition()
        script = _cond_script()
        assert handle_of(node) is not None
        assert handle_of(cond) is not None
        nid, cid, sid = node.GetID(), cond.GetObjID(), script.GetObjID()
        next_ai = ai.ArtificialIntelligence._next_id
        assert App.ArtificialIntelligence_GetAIByID(nid) is node
        assert App.TGObject_GetTGObjectPtr(cid) is cond
        assert _h.condition_script_by_id(sid) is script
    finally:
        native_combat.configure({})
    assert App.ArtificialIntelligence_GetAIByID(nid) is node
    assert App.TGObject_GetTGObjectPtr(cid) is cond
    assert App.TGObject_GetTGObjectPtr(sid) is script
    assert _h.condition_script_by_id(sid) is script
    assert _h.condition_script_by_id(cid) is None      # not a script
    assert ai.ArtificialIntelligence._next_id == next_ai
    assert (node.GetID(), cond.GetObjID(), script.GetObjID()) == (nid, cid, sid)
    del node, cond, script
    assert App.ArtificialIntelligence_GetAIByID(nid) is None
    assert App.TGObject_GetTGObjectPtr(cid) is None
    assert _h.condition_script_by_id(sid) is None


def test_a_tree_built_before_configure_resolves_its_ids_through_the_sdk_lookups():
    """The review's scenario: a tree built after `_unconfigure()`, then
    configure(): SelectTarget's `ArtificialIntelligence_GetAIByID(idRoot)`
    and a condition's CodeID mapping (`condition_script_by_id`) find them
    (each entry made at construction: the record is its C __init__'s,
    Task 17; nothing is deferred to configure())."""
    from engine.appc import native_combat
    native_combat._unconfigure()
    try:
        root = ai.PriorityListAI_Create(None, "root")
        gate = ai.ConditionalAI_Create(None, "gate")
        cs = _cond_script()
        gate.AddCondition(cs)
        root.AddAI(gate, 0)
    finally:
        native_combat.configure({})
    assert App.ArtificialIntelligence_GetAIByID(root.GetID()) is root
    assert App.ArtificialIntelligence_GetAIByID(gate.GetID()) is gate
    assert _h.condition_script_by_id(cs.GetObjID()) is cs


def test_entries_made_before_configure_keep_construction_order_for_a_reused_id(
        monkeypatch):
    """Last construction wins, as the dictionaries' overwrite did, also
    when both constructions came before configure()."""
    from engine.appc import native_combat
    monkeypatch.setattr(ai.ArtificialIntelligence, "_next_id", 47000)
    native_combat._unconfigure()
    try:
        a = ai.PlainAI_Create(None, "A")
        ai.ArtificialIntelligence._next_id = 47000
        b = ai.PlainAI_Create(None, "B")
    finally:
        native_combat.configure({})
    assert a.GetID() == b.GetID() == 47000
    assert App.ArtificialIntelligence_GetAIByID(47000) is b


def test_a_pickled_copy_made_before_configure_is_not_registered():
    """A copy rebuilt from a pickle never ran its constructor, so it makes
    no id entry, before configure() or after (test_a_pickled_copy_is_not_
    registered's rule); the originals' records and entries outlive the
    mirror's reset (Task 17), so the ids still answer the originals."""
    from engine.appc import native_combat
    node = ai.PlainAI_Create(None, "N")
    cond = _cond_script()
    blobs = pickle.dumps(node), pickle.dumps(cond)
    native_combat._unconfigure()
    try:
        node_copy, cond_copy = (pickle.loads(b) for b in blobs)
        assert handle_of(node_copy) is not None
    finally:
        native_combat.configure({})
    assert handle_of(node_copy) is not None and handle_of(cond_copy) is not None
    assert App.ArtificialIntelligence_GetAIByID(node.GetID()) is node
    assert _h.condition_script_by_id(cond.GetObjID()) is cond
    assert App.TGObject_GetTGObjectPtr(cond.GetObjID()) is cond


def test_a_failed_go_live_keeps_the_records_and_their_entries(
        monkeypatch):
    """configure() is all or nothing (Stage 7a Task 2 review M2), but an AI
    node's record is not the mirror's to take back (Task 17): a raise
    part-way leaves the node and its id entry, and the next configure()
    finds them still."""
    from engine.appc import native_combat
    native_combat._unconfigure()
    try:
        node = ai.PlainAI_Create(None, "N")
        with monkeypatch.context() as mp:
            def boom():
                raise RuntimeError("push failed")
            mp.setattr(native_combat, "_push_mirror_state", boom)
            with pytest.raises(RuntimeError, match="push failed"):
                native_combat.configure({})
        assert handle_of(node) is not None
        assert App.ArtificialIntelligence_GetAIByID(node.GetID()) is node
    finally:
        native_combat.configure({})
    assert App.ArtificialIntelligence_GetAIByID(node.GetID()) is node


def test_the_c_twin_of_get_object_by_id_answers_as_python_does(monkeypatch):
    """B6 review M1: the FireScript sync's C twin of ids.get_object_by_id
    (fire_script_bindings.cc `object_by_id`) answers every id as the Python
    lookup does: a strong entry, a weak entry, a condition from the native
    object-id map (a TGCondition and a ConditionScript), a dead weak entry
    (None, and popped), a dead condition, an AI node's id (not an object
    id), an unknown id."""
    import weakref
    import _dauntless_host as _h
    from engine.appc.ships import ShipClass
    strong = ShipClass()            # `_registry`
    weak = ShipClass()
    ids.hold_weakly(weak)           # `_weak_registry`
    cond = ai.TGCondition()
    script = _cond_script()
    # An AI node's id is not an object id (AI nodes are not TGObjects): one
    # no object id can equal.
    monkeypatch.setattr(ai.ArtificialIntelligence, "_next_id", 991000000)
    node = ai.PlainAI_Create(None, "N")
    gone_cond = ai.TGCondition()
    dead_cond = gone_cond.GetObjID()
    del gone_cond

    class _Tmp:
        pass
    dead_weak = 987654000
    cases = [strong.GetObjID(), weak.GetObjID(), cond.GetObjID(),
             script.GetObjID(), node.GetID(), 987654321, dead_cond,
             dead_weak]
    answers = []
    for lookup in (ids.get_object_by_id, _h._test_object_by_id):
        tmp = _Tmp()
        obj_ids.weak_put(dead_weak, weakref.ref(tmp))  # no callback
        del tmp
        answers.append([lookup(i) for i in cases])
        assert not obj_ids.is_weak(dead_weak)      # popped
    py, c = answers
    assert c == py
    assert py[:4] == [strong, weak, cond, script]
    assert py[4:] == [None, None, None, None]


# -- the counters stay Python ----------------------------------------------

def test_the_ai_counter_is_read_and_advanced_on_the_class(monkeypatch):
    monkeypatch.setattr(ai.ArtificialIntelligence, "_next_id", 41000)
    a = ai.PlainAI_Create(None, "A")
    b = ai.PlainAI_Create(None, "B")
    assert (a.GetID(), b.GetID()) == (41000, 41001)
    assert ai.ArtificialIntelligence._next_id == 41002
    assert App.ArtificialIntelligence_GetAIByID(41001) is b


def test_the_condition_counter_is_ids_counter_read_at_call_time(monkeypatch):
    monkeypatch.setattr(obj_ids.COUNTER, "next", 52000)
    c = _cond_script()
    assert c.GetObjID() == 52000
    assert obj_ids.take() == 52001
    assert _h.condition_script_by_id(52000) is c


def test_a_reused_id_answers_the_latest_object(monkeypatch):
    """Last registration wins, as the dictionaries' overwrite did."""
    monkeypatch.setattr(ai.ArtificialIntelligence, "_next_id", 43000)
    a = ai.PlainAI_Create(None, "A")
    ai.ArtificialIntelligence._next_id = 43000
    b = ai.PlainAI_Create(None, "B")
    assert App.ArtificialIntelligence_GetAIByID(43000) is b
    del b
    assert App.ArtificialIntelligence_GetAIByID(43000) is None
    assert a.GetID() == 43000


def test_a_pickled_copy_is_not_registered():
    """A copy rebuilt from a pickle never ran the constructor: the id still
    answers the original."""
    node = ai.PlainAI_Create(None, "N")
    copy = pickle.loads(pickle.dumps(node))
    assert copy is not node and copy.GetID() == node.GetID()
    assert App.ArtificialIntelligence_GetAIByID(node.GetID()) is node


# -- the ids view's own removals --------------------------------------------

def test_unregister_drops_only_the_object_id_view():
    cs = _cond_script()
    ids.unregister(cs.GetObjID())
    assert App.TGObject_GetTGObjectPtr(cs.GetObjID()) is None
    assert _h.condition_script_by_id(cs.GetObjID()) is cs


def test_clear_weak_drops_only_the_object_id_view():
    cs = _cond_script()
    _h.ids_clear_weak()
    assert App.TGObject_GetTGObjectPtr(cs.GetObjID()) is None
    assert _h.condition_script_by_id(cs.GetObjID()) is cs


# -- what the registries cost -----------------------------------------------

def test_no_python_registry_is_left():
    assert "_registry" not in vars(ai.ArtificialIntelligence)
    assert "_registry" not in vars(ai.ConditionScript)
    assert not hasattr(ids, "register_weak")
    assert not hasattr(ai.ArtificialIntelligence, "_allocate_id")


def _left_after(n):
    gc.collect()
    nc.drain()
    gc.collect()
    before = len(gc.get_objects())
    for _ in range(n):
        ai.PlainAI_Create(None, "N")
        _cond_script()
    gc.collect()
    nc.drain()
    gc.collect()
    return len(gc.get_objects()) - before


def test_dead_nodes_and_conditions_leave_no_tracked_object():
    """A dict of weak references kept a dead weakref per AI node ever built
    (tracked by the collector): the native map keeps nothing."""
    _left_after(5)
    assert _left_after(50) - _left_after(10) == 0


def test_the_maps_are_bounded_by_the_live_rows():
    """An entry goes when its row is freed (the drain applies the row
    token's free): nothing is left for a dead node or condition."""
    import _dauntless_host as _h
    base = _h.ai_ids_sizes()
    held = [(ai.PlainAI_Create(None, "N"), _cond_script(), ai.TGCondition())
            for _ in range(20)]
    grown = _h.ai_ids_sizes()
    assert [g - b for g, b in zip(grown, base)] == [20, 20, 40, 60]
    del held
    gc.collect()
    nc.drain()
    assert _h.ai_ids_sizes() == base
