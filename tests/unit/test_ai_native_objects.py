"""The AI nodes and conditions are native objects (C runtime phase 2 Task 17;
spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
design.md §5.1, §5.2, §10; native/src/host/ai_native_objects.h).

Pinned here: every App method of the family is a C method descriptor (the
class bodies hold no Python method); a member has no descriptor and no
Python attribute and is read and written by its C methods (the tests' one
door, tests/helpers/ai_fields.py, is the deleted descriptors' read and
write); the two found gaps BC's surface lists and the SDK calls
(``ConditionScript.GetConditionScript``: AI/Compound/Defend.py:18;
``PlainAI.SetScriptInstance``); the glue that is C (``fire_ai_done``,
``_ensure_select_target_initialized``); a member's coercions and
refusals, PreprocessStatusField's R9 mapping included; a pickle and a copy;
the off-main refusal (thread check first, nothing written); a second
__init__; and that a record outlives the per-test mirror reset.
"""
from __future__ import annotations

import copy
import pickle
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import ai, ai_driver
from engine.appc import native_combat as nc
from engine.appc.ai import (ArtificialIntelligence, BuilderAI, ConditionalAI,
                            ConditionEventCreator, ConditionScript, PlainAI,
                            PreprocessingAI, PriorityListAI, RandomAI,
                            SequenceAI, TGCondition, TGConditionHandler)
from tests.helpers import ai_fields
from tests.helpers import sdk_ai_world
from tests.helpers import event_posts

US_ACTIVE = ArtificialIntelligence.US_ACTIVE
US_DORMANT = ArtificialIntelligence.US_DORMANT

_FAMILY = (TGCondition, TGConditionHandler, ConditionScript,
           ArtificialIntelligence, PlainAI, PriorityListAI, SequenceAI,
           RandomAI, PreprocessingAI, ConditionalAI, ConditionEventCreator,
           BuilderAI)


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


# ── the shape: shadows over C ───────────────────────────────────────────────

def test_every_method_of_the_family_is_c():
    """No class of the family defines a Python method: each App method is
    the method table's C descriptor (methods/ai.def), and `__init__`,
    `__reduce_ex__`, `__setstate__` are C too (ai_objects_install)."""
    for cls in _FAMILY:
        for name, v in vars(cls).items():
            assert not callable(v) or type(v).__name__ in (
                "method_descriptor", "type"), (cls.__name__, name, type(v))
    for cls in (TGCondition, ConditionScript, ArtificialIntelligence,
                BuilderAI, ConditionEventCreator):
        assert type(vars(cls)["__init__"]).__name__ == "method_descriptor"
    for cls in (TGCondition, ArtificialIntelligence):
        assert type(vars(cls)["__reduce_ex__"]).__name__ == "method_descriptor"


def test_a_member_has_no_python_attribute():
    """A member is the record's: no descriptor on any class, nothing in the
    instance dict, the attribute absent; the native field read answers."""
    n = SequenceAI(None, "S")
    for name in ("_status", "_has_focus", "_next_update_time", "_ais",
                 "_loops_remaining", "_paused", "_name"):
        assert not any(name in vars(k) for k in type(n).__mro__), name
        assert name not in n.__dict__, name
        assert not hasattr(n, name), name
        ai_fields.get(n, name)
    assert ai_fields.get(n, "_name") == "S" and n.GetName() == "S"


def test_the_glue_bodies_are_c():
    """ai_driver.fire_ai_done and _ensure_select_target_initialized are the
    C functions (their names stay module globals the walk calls)."""
    assert ai_driver.fire_ai_done is _h.ai_fire_ai_done
    assert (ai_driver._ensure_select_target_initialized
            is _h.ai_ensure_select_target_initialized)


# ── the found gaps (spec §10, Mark "Implement both") ────────────────────────

class _CondScript:
    def __init__(self, cond, *args):
        self.cond, self.args = cond, args

    def GetTargetList(self):
        return list(self.args)


def test_get_condition_script_is_the_script_instance(monkeypatch):
    import sys
    import types
    mod = types.ModuleType("_t17_conds")
    mod.Probe = _CondScript
    monkeypatch.setitem(sys.modules, "_t17_conds", mod)
    c = ai.ConditionScript_Create("_t17_conds", "Probe", "a", "b")
    inst = c.GetConditionScript()
    assert type(inst) is _CondScript and inst.cond is c
    assert inst.GetTargetList() == ["a", "b"]
    assert c.GetConditionScript() is inst
    unimportable = ConditionScript("No.Such.Module", "Nothing")
    assert unimportable.GetConditionScript() is None


def test_defend_get_condition_script():
    """SDK AI/Compound/Defend.py:18: TargetListPerparer.Update reads its
    ConditionAttacked's script through GetConditionScript() and asks it for
    its target list (it raised AttributeError before Task 17). Walked: the
    defendee is attacked (the condition set), the preprocessor runs inside
    the walk, and no script error is reported."""
    sdk_ai_world.retire_previous_side()
    ai_driver.reset_script_error_log()
    (ours,), _target = sdk_ai_world.world()

    class _Species:                 # BasicAttack picks its module by species
        def GetSpecies(self):
            return App.SPECIES_GALAXY
    ours.GetShipProperty = lambda: _Species()
    import AI.Compound.Defend as defend
    tree = defend.CreateAI(ours, "Target")
    ours.SetAI(tree)
    prep = next(n for n in tree.GetAllAIsInTree()
                if n.GetName() == "PrepTargetList")
    inst = prep.GetPreprocessingInstance()
    script = inst.pAttackedCondition.GetConditionScript()
    import Conditions.ConditionAttacked as attacked
    assert isinstance(script, attacked.ConditionAttacked)
    assert script is inst.pAttackedCondition.__dict__["_instance"]
    assert inst.Update(0.0) == PreprocessingAI.PS_NORMAL
    inst.pAttackedCondition.SetStatus(1)
    updates = []
    real = type(inst).Update

    def counted(self, dEndTime):        # the SDK's signature (the arity probe)
        updates.append(dEndTime)
        return real(self, dEndTime)
    type(inst).Update = counted
    try:
        for i in range(30):
            ai_driver.tick_all_ai((i + 1) / 60.0)
    finally:
        type(inst).Update = real
    assert updates, "the walk never ran Defend's preprocessor"
    assert not ai_driver._reported_script_errors
    sdk_ai_world.retire_previous_side()


class _Leaf:
    def GotFocus(self):
        pass

    def Update(self):
        return US_ACTIVE


def test_set_script_instance_round_trips():
    n = PlainAI(None, "leaf")
    leaf = _Leaf()
    n.SetScriptInstance(leaf)
    assert n.GetScriptInstance() is leaf and n._script_instance is leaf
    dump = _h.combat_dump(_h.handle_of(n))
    assert (dump["ain_script_inst_set"], dump["ain_script_inst_addr"],
            dump["ain_focus_got"]) == (1, id(leaf), 1)
    n.SetScriptInstance(None)
    dump = _h.combat_dump(_h.handle_of(n))
    assert (dump["ain_script_inst_set"], dump["ain_focus_got"]) == (0, 0)
    bag = n.GetScriptInstance()       # none set: the engine's data bag
    assert isinstance(bag, ai._AIScriptInstance) and n.GetScriptInstance() is bag


def test_a_set_script_instance_leaf_is_walked():
    n = PlainAI(None, "leaf")

    class Counting(_Leaf):
        updates = 0

        def Update(self):
            Counting.updates += 1
            return US_ACTIVE

        def GetNextUpdateTime(self):
            return 0.0
    n.SetScriptInstance(Counting())
    ai_driver.tick_ai(n, 0.0)
    assert Counting.updates == 1 and n.HasFocus() == 1


# ── the members' writes (the deleted descriptors' rules) ────────────────────

def test_an_int_member_takes_an_int_a_bool_or_an_integral_float():
    n = PlainAI()
    for v, want in ((2, 2), (True, 1), (3.0, 3)):
        ai_fields.put(n, "_status", v)
        assert ai_fields.get(n, "_status") == want
        assert type(ai_fields.get(n, "_status")) is int
    for bad in (2.5, "1", 2 ** 70, None, float("nan")):
        with pytest.raises(TypeError, match="cannot hold"):
            ai_fields.put(n, "_status", bad)
    assert ai_fields.get(n, "_status") == 3


def test_a_float_and_a_bool_member():
    n = PlainAI()
    ai_fields.put(n, "_next_update_time", 2)
    assert ai_fields.get(n, "_next_update_time") == 2.0
    with pytest.raises(TypeError):
        ai_fields.put(n, "_next_update_time", "2")
    ai_fields.put(n, "_interruptable", [])
    assert ai_fields.get(n, "_interruptable") is False and n.IsInterruptable() == 0


class _EqAll:
    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False


def test_the_preprocess_status_maps_by_r9_and_counts():
    pre = PreprocessingAI()
    before = _h.ai_member_counts()["last_status_coerced"]
    for v, want in ((3, 3), (7, 4), (True, 1), (2.0, 2), (_EqAll(), 1),
                    ("x", 4)):
        ai_fields.put(pre, "_last_preprocess_status", v)
        assert ai_fields.get(pre, "_last_preprocess_status") == want, v
    assert _h.ai_member_counts()["last_status_coerced"] - before == 5


def test_a_set_status_post_and_handlers():
    """SetStatus: int(status), a handler's ConditionChanged while active,
    then ET_AI_CONDITION_CHANGED through App.g_kEventManager's C AddEvent
    (seen through the TEST-ONLY post observer)."""
    posted = []
    c = TGCondition()

    class Handler:
        seen = []

        def ConditionChanged(self, cond):
            Handler.seen.append(cond.GetStatus())
    h = Handler()
    c.AddHandler(h)
    c.AddHandler(h)                           # a second add is the same entry
    assert ai_fields.live_handlers(c) == [h]
    with event_posts.observing(lambda e, _orig: posted.append(
            (e.GetEventType(), e.GetInt(), e.GetSource() is c))):
        c.SetStatus(1)                        # inactive: no handler call
        c.SetActive()
        c.SetStatus("2")
        c.SetStatus(2.9)                      # int(): 2, no change
    assert Handler.seen == [2]
    assert posted == [(App.ET_AI_CONDITION_CHANGED, 1, True),
                      (App.ET_AI_CONDITION_CHANGED, 2, True)]
    del h
    import gc
    gc.collect()
    assert ai_fields.live_handlers(c) == [] and c._handlers == []


def test_a_pickle_and_a_copy_carry_members_and_slots():
    p = PriorityListAI(None, "P")
    child = PlainAI(None, "c")
    p.AddAI(child, 4)
    p.Pause()
    ai_fields.put(p, "_next_update_time", 7.5)
    for dup in (pickle.loads(pickle.dumps(p)), copy.copy(p)):
        assert dup is not p and _h.handle_of(dup) != _h.handle_of(p)
        assert dup.GetName() == "P" and dup.IsPaused() == 1
        assert ai_fields.get(dup, "_next_update_time") == 7.5
        prios = [pr for pr, _a in ai_fields.get(dup, "_ais")]
        assert prios == [4]
    c = ConditionScript()
    c.SetStatus(3)
    d = pickle.loads(pickle.dumps(c))
    assert d.GetStatus() == 3 and d.GetObjID() == c.GetObjID()


def test_an_off_main_write_is_refused_first():
    """AB-2: every write off native_combat._MAIN_IDENT's thread raises
    RuntimeError before anything is written (the descriptors queued it)."""
    n = SequenceAI(None, "S")
    c = TGCondition()
    leaf = PlainAI(None, "l")
    errors = []
    writes = [lambda: n.SetLoopCount(5), lambda: n.Pause(),
              lambda: n.AddAI(leaf), lambda: n.ForceUpdate(),
              lambda: c.SetStatus(4), lambda: c.SetActive(),
              lambda: PlainAI(None, "x")]

    def run():
        for w in writes:
            try:
                w()
            except RuntimeError as e:
                errors.append(str(e))
    t = threading.Thread(target=run)
    t.start()
    t.join()
    assert len(errors) == len(writes) and all("main thread" in e
                                             for e in errors), errors
    assert n.GetLoopCount() == 1 and n.IsPaused() == 0
    assert ai_fields.get(n, "_ais") == ()
    assert c.GetStatus() == 0 and c.IsActive() == 0


def _slot_state(cec, cond, node, builder):
    """Every Python-object slot the slot writers below write, as values."""
    return (tuple(cec.GetConditions()), cec.GetEvent(),
            tuple(ai_fields.live_handlers(cond)), cond.IsActive(),
            {k: tuple(v) for k, v in node.GetExternalFunctions().items()},
            builder.GetAIBlock("blk"), tuple(builder.GetDependencies()),
            tuple(builder.GetDependencyObjects()))


def test_an_off_main_slot_write_is_refused_first_every_time():
    """Task 17 review I2: the methods that write a Python-object slot (a
    ConditionEventCreator's conditions and event, a condition's handler
    list, a node's external-function map, a BuilderAI's blocks and
    dependencies) are main-thread only like the record writes: off it each
    raises RuntimeError naming itself BEFORE any effect (AddCondition used
    to append and register its handler, then raise in the activation),
    every time; on the main thread each lands."""
    cec = ConditionEventCreator()
    cond = TGCondition()
    other = TGCondition()
    node = PlainAI(None, "n")
    builder = BuilderAI(None, "b", "No.Such.Module")
    watcher = TGConditionHandler()
    fn = ("Mod", "Fn")
    writes = {
        "AddCondition": lambda: cec.AddCondition(cond),
        "RemoveCondition": lambda: cec.RemoveCondition(other),
        "SetEvent": lambda: cec.SetEvent(App.TGEvent_Create()),
        "ConditionChanged": lambda: cec.ConditionChanged(cond),
        "AddHandler": lambda: other.AddHandler(watcher),
        "RemoveHandler": lambda: other.RemoveHandler(watcher),
        "RegisterExternalFunction":
            lambda: node.RegisterExternalFunction("F", {"CodeID": 1}),
        "UnregisterExternalFunction":
            lambda: node.UnregisterExternalFunction("G"),
        "AddAIBlock": lambda: builder.AddAIBlock("blk", fn),
        "AddDependency": lambda: builder.AddDependency("blk", "dep"),
        "AddDependencyObject":
            lambda: builder.AddDependencyObject("blk", "obj", cond),
        "__init__": lambda: ConditionEventCreator(),
    }
    # The state each refusal must leave: one that RemoveCondition /
    # RemoveHandler / UnregisterExternalFunction would change.
    cec.AddCondition(other)
    other.AddHandler(watcher)
    node.RegisterExternalFunction("G", {"CodeID": 2})
    before = _slot_state(cec, cond, node, builder)
    refused = {}

    def run():
        for _ in range(3):
            for name, w in writes.items():
                try:
                    w()
                except RuntimeError as e:
                    refused.setdefault(name, []).append(str(e))
    t = threading.Thread(target=run)
    t.start()
    t.join()
    assert set(refused) == set(writes), set(writes) - set(refused)
    for name, msgs in refused.items():
        assert len(msgs) == 3, name
        assert all("main thread" in m and name in m for m in msgs), msgs
    assert _slot_state(cec, cond, node, builder) == before
    assert not nc._pending_pushes
    # The main-thread control: each lands.
    for name, w in writes.items():
        w()
    after = _slot_state(cec, cond, node, builder)
    assert after[0] == (cond,) and after[1] is not None
    assert ai_fields.live_handlers(other) == [] and cond.IsActive() == 1
    assert set(after[4]) == {"F"}
    assert after[5] == fn and after[6] == (("blk", "dep"),)
    assert after[7] == (("blk", "obj", cond),)


def test_the_live_handlers_are_read_in_c():
    """Task 17 review Minor 1: a condition's live handlers (its `_handlers`
    slot: weak references, a handler that cannot be weakly referenced held
    strongly), in registration order, are the C list the native SetStatus
    fans out over (`_h.condition_live_handlers`); an object with no
    handler list answers None. ai_teardown has no Python copy."""
    from engine.appc import ai_teardown
    assert not hasattr(ai_teardown, "_live_handlers")
    c = TGCondition()
    a, b = TGConditionHandler(), TGConditionHandler()
    c.AddHandler(a)
    c.AddHandler(b)
    assert _h.condition_live_handlers(c) == [a, b]
    del a
    assert _h.condition_live_handlers(c) == [b]
    assert _h.condition_live_handlers(object()) is None


def test_a_second_init_resets_the_record():
    n = PlainAI(None, "first")
    h = _h.handle_of(n)
    n.Pause()
    ai_fields.put(n, "_status", US_DORMANT)
    PlainAI.__init__(n, None, "second")
    assert _h.handle_of(n) == h
    assert n.GetName() == "second" and n.IsPaused() == 0 and n.IsActive() == 1


def test_a_record_outlives_the_per_test_mirror_reset():
    n = PlainAI(None, "kept")
    c = TGCondition()
    c.SetStatus(2)
    h = _h.handle_of(n)
    nc.forget_rows()
    _h.combat_clear()
    assert _h.handle_of(n) == h and n.GetName() == "kept"
    assert c.GetStatus() == 2
    assert ai_driver.tick_ai(n, 0.0) == US_ACTIVE


def test_a_reference_whose_row_is_gone_reads_its_keep():
    """A node's record outlives a test's mirror wipe, which frees its
    ship's Object row: GetShip reads the ship it was given (its keep), not
    None (the old descriptor read a stale handle's dict copy)."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    n = PlainAI(ship, "n")
    assert n.GetShip() is ship
    nc.forget_rows()
    _h.combat_clear()
    assert n.GetShip() is ship and n.GetObject() is ship


# ── A condition's row held across Python: fetched again (OD-R7, checkpoint A
# sweep A6-1 R-t8-2): bool() of the value makes conditions until this
# condition's row has moved (the table's std::vector grew); the write lands
# on the moved row.

def test_a_condition_member_write_lands_on_the_moved_row():
    from tests.helpers import row_growth
    cond = TGCondition()
    active = row_growth.Mover(True, _h.handle_of(cond), TGCondition)
    ai_fields.put(cond, "_active", active)
    assert active.moved
    assert ai_fields.get(cond, "_active") is True


def test_sequence_get_ai_reads_the_moved_row_after_int_of_its_index():
    """SequenceAI.GetAI(index): int(index) runs Python that moves the
    node's row and adds a child; the children are read from the moved row
    (checkpoint A sweep A9a item 2)."""
    from tests.helpers import row_growth
    seq = SequenceAI(None, "S")
    child = PlainAI(None, "c")
    state = {"keep": []}
    row_growth.prepare(_h.handle_of(seq), lambda: PlainAI(None, "x"),
                       state["keep"])

    class Index:
        def __index__(self):
            if "moved" not in state:
                state["moved"] = row_growth.grow_until_moved(
                    _h.handle_of(seq), lambda: PlainAI(None, "x"),
                    state["keep"])
                seq.AddAI(child)
            return 0

        __int__ = __index__

    assert seq.GetAI(Index()) is child
    assert state["moved"]


def test_node_release_checks_the_node_before_it_asks_its_flags():
    """ai_node_release(node, script, pre): the node (and the thread) first;
    the flags' truth tests run caller code, so they are asked only for a
    real node (checkpoint A sweep A9a item 13)."""
    asked = []

    class Flag:
        def __bool__(self):
            asked.append(1)
            return True

    with pytest.raises(Exception) as e:
        _h.ai_node_release(object(), Flag(), Flag())
    assert not isinstance(e.value, SystemError)
    assert asked == []
    n = PlainAI(None, "n")
    _h.ai_node_release(n, Flag(), Flag())
    assert asked == [1, 1]


def test_a_copy_holds_each_dict_entry_across_its_keys_hash():
    """__reduce_ex__ copies the instance dict entry by entry; storing an
    entry hashes its key, and a key that is no str can run Python there:
    this one empties the node's dict, dropping the last references to the
    entries still to be copied. The copy is of a private snapshot, so every
    entry is alive when it is stored (checkpoint A sweep A9c)."""
    import weakref

    class _Value:
        pass

    class _Key:
        armed = False

        def __hash__(self):
            if _Key.armed:
                _Key.armed = False
                node.__dict__.clear()
            return 7

        def __eq__(self, other):
            return self is other

    node = PlainAI(None, "Copied")
    key = _Key()
    value = _Value()
    alive = weakref.ref(value)
    node.__dict__[key] = value
    node.__dict__["zz_after"] = _Value()
    after = weakref.ref(node.__dict__["zz_after"])
    del value
    _Key.armed = True
    state = node.__reduce_ex__(2)[2]
    assert not _Key.armed and node.__dict__ == {}
    assert alive() is not None and state[key] is alive()
    assert after() is not None and state["zz_after"] is after()
