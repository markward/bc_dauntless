"""Stage 7c Task 3: `ShipClass._ai` and the 16 AI node fields are C++-owned
(native App layer Stage 7c, spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§2 rows 10-26, §3, §4.4, §4.5, §5, §7, §8, §9 traps 1, 4, 6; our design).

Pinned here: each field is the declared owned kind and no owned name sits in
the instance dict while the row lives; the kept kinds (`_preprocessing_
instance`, `_preprocessing_method`, `_evaluation_function`) read back the
very object written, their row presence (and `_preprocessing_method`'s ""
vs None vs a non-str); an instance write clears the SelectTarget latch;
`_ais` and `_conditions` read tuples, a member with no row drawn from the
side list; `GetAllAIsInTree` and the inspector over tuples; `Reset` reaches
the preprocessor instance's own Reset (SDK-visible: TractorDockTargets); a
bool condition status stores int(True) (P14 is gone; the Task 1 ruling I2);
a pickle round trip with a -2 child and each kept kind; forget_rows' hand
back and re-registration; the `_ais` version and the rebind STASH (spec
§5.4): a rebind inside a bridge op while a loop is open stashes once, the
diverged loop reads the old list from it, and its members live until the
pin is released, while a rebind with no loop open stashes nothing; the
RandomAI draw's `_current_child` store is the C ref_store only for the stock
descriptor. Boots nothing."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import pickle
import weakref

import pytest

import _dauntless_host as _h

from engine.appc import ai_driver
from engine.appc import native_combat as nc
from engine.appc.ai import (ArtificialIntelligence, BuilderAI, ConditionalAI,
                            PlainAI, PreprocessingAI, PriorityListAI,
                            RandomAI, SequenceAI, TGCondition)
from engine.appc.ships import ShipClass
from engine.ui import ai_inspector_model
from tests.helpers.rowless import forget_row

US_ACTIVE = ArtificialIntelligence.US_ACTIVE
US_DONE = ArtificialIntelligence.US_DONE
US_DORMANT = ArtificialIntelligence.US_DORMANT

#: (class, name) -> the owned kind it is declared as.
KINDS = {
    (ShipClass, "_ai"): nc.OwnedAiRoot,
    (TGCondition, "_status"): nc.OwnedScalar,
    (ArtificialIntelligence, "_ship"): nc.OwnedRef,
    (ArtificialIntelligence, "_interruptable"): nc.OwnedScalar,
    (PriorityListAI, "_ais"): nc.OwnedChildList,
    (SequenceAI, "_ais"): nc.OwnedChildList,
    (RandomAI, "_ais"): nc.OwnedChildList,
    (SequenceAI, "_skip_dormant"): nc.OwnedScalar,
    (RandomAI, "_current_child"): nc.OwnedRef,
    (PreprocessingAI, "_contained_ai"): nc.OwnedRef,
    (ConditionalAI, "_contained_ai"): nc.OwnedRef,
    (PreprocessingAI, "_preprocessing_instance"): nc.OwnedKeptInstance,
    (PreprocessingAI, "_preprocessing_method"): nc.OwnedKeptMethod,
    (ConditionalAI, "_evaluation_function"): nc.OwnedKeptCallable,
    (ConditionalAI, "_conditions"): nc.OwnedRefList,
    (BuilderAI, "_activated"): nc.OwnedScalar,
    (BuilderAI, "_activation_failed"): nc.OwnedScalar,
}

#: The 7c node names that must never be an instance-dict key with a row.
NODE_NAMES = {"_ship", "_interruptable", "_ais", "_skip_dormant",
              "_current_child", "_contained_ai", "_preprocessing_instance",
              "_preprocessing_method", "_evaluation_function", "_conditions",
              "_activated", "_activation_failed"}


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _row(o):
    return handle_of(o)


def _dump(o):
    return _h.combat_dump(_row(o))


def _no_owned_name_in_dict(o):
    assert handle_of(o) is not None
    leaked = (NODE_NAMES | {"_status"}) & set(o.__dict__)
    assert not leaked, sorted(leaked)


class _Plain:
    """A member the mirror cannot name (no row); picklable."""


class _Inst:
    """A picklable preprocessor instance with a class-level DamageEvent."""

    def __init__(self):
        self.resets = 0

    def DamageEvent(self, evt):
        pass

    def Update(self, dt=None):
        return 0

    def Reset(self):
        self.resets += 1


def _eval(*statuses):
    return US_ACTIVE


# ── the declarations ──────────────────────────────────────────────────────

def test_the_17_fields_are_owned_kinds():
    for (cls, name), kind in KINDS.items():
        d = vars(cls)[name]
        assert type(d) is kind, (cls.__name__, name, type(d))
    assert vars(TGCondition)["_status"]._type is int
    assert vars(TGCondition)["_status"]._key == "cond_status"
    assert vars(SequenceAI)["_skip_dormant"]._type is bool
    assert vars(ArtificialIntelligence)["_interruptable"]._type is bool
    assert vars(BuilderAI)["_activated"]._key == "ain_activated"
    assert vars(PriorityListAI)["_ais"]._priority is True
    assert vars(SequenceAI)["_ais"]._priority is False
    assert vars(ShipClass)["_ai"]._key == "ai_root"


def test_no_owned_name_in_the_dict_while_the_row_lives():
    ship = ShipClass()
    p = PriorityListAI(ship)
    s = SequenceAI(ship)
    r = RandomAI(ship)
    pre = PreprocessingAI(ship)
    c = ConditionalAI(ship)
    b = BuilderAI(ship)
    leaf = PlainAI(ship)
    p.AddAI(leaf, 1)
    p.AddAI(_Plain(), 2)                    # a -2 member: kept, not named
    s.AddAI(leaf)
    s.SetSkipDormant(1)
    r.AddAI(leaf)
    r._current_child = _Plain()             # a -2 referent: kept
    pre.SetPreprocessingMethod(_Inst(), "Update")
    pre.SetContainedAI(leaf)
    c.SetEvaluationFunction(_eval)
    c.AddCondition(TGCondition())
    c.SetContainedAI(_Plain())
    b._activated = True
    ship.SetAI(p)
    for o in (p, s, r, pre, c, b, leaf):
        _no_owned_name_in_dict(o)
    assert "_ai" not in ship.__dict__  # owned-guard: the owned invariant
    cond = TGCondition()
    cond.SetStatus(1)
    _no_owned_name_in_dict(cond)


# ── the kept kinds (spec §4.4) ────────────────────────────────────────────

def test_the_preprocessing_instance_reads_back_itself_and_its_presence():
    pre = PreprocessingAI()
    assert pre._preprocessing_instance is None
    assert _dump(pre)["ain_pre_inst_set"] == 0
    inst = _Inst()
    pre._preprocessing_instance = inst
    assert pre._preprocessing_instance is inst
    row = _dump(pre)
    assert (row["ain_pre_inst_set"], row["ain_pre_inst_addr"],
            row["ain_pre_inst_damage_event"]) == (1, id(inst), 1)
    assert pre.__dict__["_preprocessing_instance_keep"] is inst
    pre._preprocessing_instance = None
    assert pre._preprocessing_instance is None
    assert "_preprocessing_instance_keep" not in pre.__dict__
    assert (_dump(pre)["ain_pre_inst_set"],
            _dump(pre)["ain_pre_inst_addr"]) == (0, 0)


def test_a_falsy_instance_is_present():
    class _Falsy:
        def __bool__(self):
            return False
    pre, inst = PreprocessingAI(), _Falsy()
    pre._preprocessing_instance = inst
    assert pre._preprocessing_instance is inst
    assert _dump(pre)["ain_pre_inst_set"] == 1


def test_an_instance_write_clears_the_select_latch():
    pre = PreprocessingAI()
    pre._preprocessing_instance = _Inst()
    _h.combat_set_i(_row(pre), nc._fid("ain_select_latched"), 1)
    pre._preprocessing_instance = _Inst()
    assert _dump(pre)["ain_select_latched"] == 0
    _h.combat_set_i(_row(pre), nc._fid("ain_select_latched"), 1)
    pre._preprocessing_instance = None
    assert _dump(pre)["ain_select_latched"] == 0


@pytest.mark.parametrize("value,row", [
    ("Update", (1, 1, None)),           # an exact str: its interned id
    ("", (1, 0, None)),                 # set, falsy, an id all the same
    (None, (0, 0, -1)),                 # not set
    (5, (1, 1, -1)),                    # set and true, no id
    (0, (1, 0, -1)),                    # set and falsy, no id
])
def test_the_preprocessing_method_set_truth_and_id(value, row):
    pre = PreprocessingAI()
    pre._preprocessing_method = value
    assert pre._preprocessing_method is value
    got = _dump(pre)
    assert (got["ain_pre_method_set"], got["ain_pre_method_truth"]) == row[:2]
    if row[2] is None:
        assert got["ain_pre_method_id"] == nc._method_id(value) >= 0
    else:
        assert got["ain_pre_method_id"] == row[2]


def test_the_method_keeps_its_identity_not_the_interned_one():
    pre = PreprocessingAI()
    name = "".join(["Up", "date"])      # equal to, not the interned "Update"
    pre._preprocessing_method = name
    assert pre._preprocessing_method is name


def test_the_evaluation_function_reads_back_itself():
    c = ConditionalAI()
    assert c._evaluation_function is None
    c.SetEvaluationFunction(_eval)
    assert c.GetEvaluationFunction() is _eval
    assert (_dump(c)["ain_eval_fn_set"], _dump(c)["ain_eval_fn_addr"]) == \
        (1, id(_eval))
    c.SetEvaluationFunction(None)
    assert c._evaluation_function is None
    assert (_dump(c)["ain_eval_fn_set"], _dump(c)["ain_eval_fn_addr"]) == \
        (0, 0)


def test_reset_reaches_the_preprocessor_instances_reset():
    """Spec §9 trap 1 (SDK-visible: AI/Compound/TractorDockTargets.py:20
    calls Reset on its contained AI): Reset reads the kept instance, never
    a dict copy, so the preprocessor's own Reset still runs."""
    pre, inst = PreprocessingAI(), _Inst()
    pre.SetPreprocessingMethod(inst, "Update")
    pre.Reset()
    assert inst.resets == 1


# ── the condition status (P14 gone; Task 1 ruling I2) ─────────────────────

def test_a_bool_status_stores_int_true():
    t = TGCondition()
    t._status = True
    assert t._status == 1 and type(t._status) is int
    assert _dump(t)["cond_status"] == 1
    assert "cond_status_exact" not in _dump(t)
    t.SetStatus(False)
    assert t.GetStatus() == 0 and type(t.GetStatus()) is int


@pytest.mark.parametrize("bad", [2.5, "1", 2**70, None])
def test_a_status_the_row_cannot_hold_is_refused(bad):
    t = TGCondition()
    t.SetStatus(3)
    before = nc.setter_refusals().get("_status", 0)
    with pytest.raises(TypeError):
        t._status = bad
    assert nc.setter_refusals()["_status"] == before + 1
    assert t._status == 3 and _dump(t)["cond_status"] == 3


# ── the read shapes (spec §4.5) ───────────────────────────────────────────

def test_child_lists_and_conditions_read_tuples():
    p, s, c = PriorityListAI(), SequenceAI(), ConditionalAI()
    a, b, cond = PlainAI(), PlainAI(), TGCondition()
    p.AddAI(a, 2)
    p.AddAI(b, 1)
    s.AddAI(a)
    c.AddCondition(cond)
    assert p._ais == ((1, b), (2, a)) and type(p._ais) is tuple
    assert s._ais == (a,) and type(s._ais) is tuple
    assert c._conditions == (cond,) and type(c._conditions) is tuple
    with pytest.raises(AttributeError):
        p._ais.append((3, a))           # an in-place edit raises


def test_a_member_with_no_row_is_drawn_from_the_side_list():
    s = SequenceAI()
    a, plain = PlainAI(), _Plain()
    s.AddAI(a)
    s.AddAI(plain)
    s.AddAI(None)
    assert s._ais == (a, plain, None)
    assert _dump(s)["ain_ais"] == [_row(a), nc.REF_UNREPRESENTABLE,
                                   nc.REF_UNREPRESENTABLE]
    assert s.__dict__["_ais_unnamed"] == [plain, None]


def test_get_all_ais_in_tree_follows_tuples():
    p, s, pre, leaf = PriorityListAI(), SequenceAI(), PreprocessingAI(), \
        PlainAI()
    pre.SetContainedAI(leaf)
    s.AddAI(pre)
    p.AddAI(s, 1)
    assert p.GetAllAIsInTree() == [p, s, pre, leaf]


def test_the_inspector_reads_tuples():
    p, s, c, leaf = PriorityListAI(), SequenceAI(), ConditionalAI(), \
        PlainAI()
    c.AddCondition(TGCondition())
    c.SetContainedAI(leaf)
    s.AddAI(c)
    p.AddAI(s, 4)
    out = ai_inspector_model.serialize_ai_tree(p)
    assert [k["priority"] for k in out["children"]] == [4]
    seq = out["children"][0]
    assert len(seq["children"]) == 1
    assert len(seq["children"][0]["conditions"]) == 1
    pre = PreprocessingAI()
    pre.SetPreprocessingMethod(_Inst(), "Update")
    got = ai_inspector_model.serialize_ai_tree(pre)
    assert got["preprocessing_method"] == "Update"
    assert got["preprocessor"] is not None


# ── the root (ShipClass._ai) ──────────────────────────────────────────────

def test_the_root_writes_ai_root_and_has_ai():
    ship, a = ShipClass(), PlainAI()
    ship.SetAI(a)
    assert ship.GetAI() is a
    assert (_dump(ship)["ai_root"], _dump(ship)["has_ai"]) == (_row(a), 1)
    plain = _Plain()
    ship._ai = plain                        # -2: kept, GetAI resolves it
    assert ship.GetAI() is plain
    assert (_dump(ship)["ai_root"], _dump(ship)["has_ai"]) == (-2, 1)
    ship._ai = None
    assert ship.GetAI() is None
    assert (_dump(ship)["ai_root"], _dump(ship)["has_ai"]) == (-1, 0)


# ── pickling (spec §9 trap 6) ─────────────────────────────────────────────

def test_a_pickle_round_trip_keeps_each_kept_kind_and_a_minus_two_child():
    s = SequenceAI(None, "seq")
    leaf = PlainAI(None, "leaf")
    s.AddAI(leaf)
    s.AddAI(_Plain())
    pre = PreprocessingAI(None, "pre")
    pre.SetPreprocessingMethod(_Inst(), "Update")
    s.AddAI(pre)
    c = ConditionalAI(None, "cond")
    c.SetEvaluationFunction(_eval)          # (a condition holds weak
    s.AddAI(c)                              # handler refs: not picklable)
    s2 = pickle.loads(pickle.dumps(s))
    leaf2, plain2, pre2, c2 = s2._ais
    assert type(leaf2) is PlainAI and type(plain2) is _Plain
    assert _dump(s2)["ain_ais"] == [_row(leaf2), nc.REF_UNREPRESENTABLE,
                                    _row(pre2), _row(c2)]
    assert type(pre2._preprocessing_instance) is _Inst
    assert pre2._preprocessing_method == "Update"
    assert _dump(pre2)["ain_pre_method_set"] == 1
    assert c2._evaluation_function is _eval
    assert c2._conditions == ()
    for o in (s2, pre2, c2):
        _no_owned_name_in_dict(o)
        assert not any(k.endswith("_keep") and k[:-5] in NODE_NAMES
                       and o.__dict__[k] is None for k in o.__dict__)


# ── hand back and re-registration (forget_rows) ───────────────────────────

def test_hand_back_and_re_registration_round_trip():
    ship = ShipClass()
    p = PriorityListAI(ship)
    leaf, plain = PlainAI(ship), _Plain()
    p.AddAI(leaf, 1)
    p.AddAI(plain, 2)
    pre, inst = PreprocessingAI(ship), _Inst()
    pre.SetPreprocessingMethod(inst, "Update")
    pre.SetContainedAI(p)
    c = ConditionalAI(ship)
    c.SetEvaluationFunction(_eval)
    cond = TGCondition()
    cond.SetStatus(4)
    c.AddCondition(cond)
    c.SetContainedAI(pre)
    ship.SetAI(c)

    def values():
        return (p._ais, p._ship, pre._preprocessing_instance,
                pre._preprocessing_method, pre._contained_ai,
                c._evaluation_function, tuple(c._conditions),
                c._contained_ai,
                cond._status, ship._ai)
    before = values()
    forget_row(p, pre, c, cond)
    for o, name in ((p, "_ais"), (pre, "_preprocessing_instance"),
                    (pre, "_preprocessing_method"),
                    (c, "_evaluation_function"), (c, "_conditions")):
        assert name in o.__dict__, name         # handed back into the dict
        assert name + "_keep" not in o.__dict__, name
    assert values() == before
    for o in (p, pre, c):
        nc.register(o, "AiNode")
    nc.register(cond, "Condition")
    for o in (p, pre, c, cond):
        _no_owned_name_in_dict(o)
    assert values() == before
    assert _dump(p)["ain_ais"] == [_row(leaf), nc.REF_UNREPRESENTABLE]
    assert _dump(p)["ain_ais_priority"] == [1, 2]
    assert _dump(pre)["ain_pre_inst_addr"] == id(inst)
    assert _dump(cond)["cond_status"] == 4


# ── the `_ais` version and the rebind stash (spec §5) ─────────────────────

class _Rebinder:
    """A leaf script whose Update runs `then` once (inside its plain_step
    bridge op) and records each call."""

    def __init__(self, then=None):
        self.then = then
        self.calls = 0

    def Update(self):
        self.calls += 1
        if self.then is not None:
            then, self.then = self.then, None
            then()
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 0.0


def _leaf(script):
    n = PlainAI(None, "leaf")
    n._script_instance = script
    return n


def test_a_rebind_with_no_loop_open_stashes_nothing():
    p = PriorityListAI()
    a, b = PlainAI(), PlainAI()
    p.AddAI(a, 1)
    p.AddAI(b, 2)
    before = _h.aitree_list_counts()["stashed"]
    v0 = _dump(p)["ain_ais_version"]
    p.RemoveAI(b)
    assert _dump(p)["ain_ais_version"] != v0
    assert _h.aitree_list_counts()["stashed"] == before


def test_a_rebind_inside_an_op_with_a_loop_open_stashes_once():
    """The PriorityList's loop is open (its version pinned) while its first
    child's step runs: that step's RemoveAI of the second child rebinds the
    list, which saves the old content into the pin, ONCE. The removed
    member lives on in the stash (Python's iterator holds the old list)
    until the loop releases its pin, then it goes."""
    root = PriorityListAI(None, "root")
    seen = {}

    def rebind():
        before = _h.aitree_list_counts()["stashed"]
        root.RemoveAI(seen["b"]())
        seen["stashed"] = _h.aitree_list_counts()["stashed"] - before
        gc.collect()
        seen["alive_in_op"] = seen["b"]() is not None
    a = _leaf(_Rebinder(rebind))
    b = PlainAI(None, "b")
    root.AddAI(a, 1)
    root.AddAI(b, 2)
    seen["b"] = weakref.ref(b)
    del b
    ai_driver.tick_ai(root, 0.0)
    assert seen["stashed"] == 1
    assert seen["alive_in_op"] is True       # held by the stash
    _h.aitree_release_walk_state()
    gc.collect()
    assert seen["b"]() is None               # the pin let it go
    assert [c for _p, c in root._ais] == [a]


class _Removing:
    """An EvalFunc that rebinds the list being scanned, then reads the
    ConditionalAI dormant, so the scan goes on to the next child."""

    def __init__(self, root, victim):
        self.root, self.victim = root, victim

    def __call__(self, *statuses):
        if self.victim is not None:
            victim, self.victim = self.victim, None
            self.root.RemoveAI(victim)
        return US_DORMANT


def test_a_diverged_loop_goes_on_over_the_stash():
    """Python's for loop goes on over the list it began with: a child the
    rebind removed is still dispatched this tick (the vectors' R7 scenes
    pin the whole walk; this pins the stash's read on its own)."""
    root = PriorityListAI(None, "root")
    cond = ConditionalAI(None, "gate")
    cond.AddCondition(TGCondition())
    script = _Rebinder()
    leaf = _leaf(script)
    cond.SetEvaluationFunction(_Removing(root, leaf))
    root.AddAI(cond, 1)
    root.AddAI(leaf, 2)
    ai_driver.tick_ai(root, 0.0)
    assert script.calls == 1                 # read from the stash
    assert [c for _p, c in root._ais] == [cond]


def test_an_edit_keeps_the_version_and_a_rebind_takes_a_new_one():
    p, s = PriorityListAI(), SequenceAI()
    a, b = PlainAI(), PlainAI()
    v = _dump(p)["ain_ais_version"]
    assert v != 0
    p.AddAI(a, 1)
    p.AddAI(b, 2)
    assert _dump(p)["ain_ais_version"] == v
    p.RemoveAI(a)
    v2 = _dump(p)["ain_ais_version"]
    assert v2 not in (0, v)
    p.RemoveAIByPriority(2)
    assert _dump(p)["ain_ais_version"] not in (0, v, v2)
    w = _dump(s)["ain_ais_version"]
    assert w not in (0, v, v2)
    s.AddAI(a)
    s.AddAI(b)
    s.RemoveAI(a)
    s.RemoveAIByIndex(0)
    assert _dump(s)["ain_ais_version"] == w
    s._ais = [a]
    assert _dump(s)["ain_ais_version"] != w


# ── the RandomAI draw's store (spec §7, Task 2 review m3) ─────────────────

def test_the_draw_store_is_c_for_the_stock_descriptor():
    r = RandomAI()
    a = _leaf(_Rebinder())
    r.AddAI(a)
    before = _h.aitree_list_counts()
    ai_driver.tick_ai(r, 0.0)
    after = _h.aitree_list_counts()
    assert after["child_store_c"] == before["child_store_c"] + 1
    assert after["child_store_attr"] == before["child_store_attr"]
    assert r._current_child is a
    assert _dump(r)["ain_current_child"] == _row(a)
    assert r.__dict__["_current_child_keep"] is a
    assert "_current_child" not in r.__dict__  # owned-guard: the owned invariant


@pytest.mark.parametrize("attr,value", [
    ("_part_key", True), ("_target", "Object"),
    ("_key", "ain_contained"), ("_keep", "_other_keep"),
])
def test_a_descriptor_that_is_not_stock_is_called(monkeypatch, attr, value):
    """Every part of the stock check is the caller's (ref_store leaves
    `_key`, `_target` and `_part_key` to it; `_lazy` went with the lazy
    property registration, C runtime phase 2 Task 7): a descriptor
    differing in any one runs through setattr. RandomAI's version tag is
    bumped (a class attribute set) so the cached verdict is re-decided."""
    d = vars(RandomAI)["_current_child"]
    monkeypatch.setattr(d, attr, value)
    monkeypatch.setattr(RandomAI, "_probe_bump", 1, raising=False)
    r = RandomAI()
    a = _leaf(_Rebinder())
    r.AddAI(a)
    before = _h.aitree_list_counts()
    try:
        ai_driver.tick_ai(r, 0.0)
    except Exception:  # noqa: BLE001 - the altered descriptor may refuse
        pass
    after = _h.aitree_list_counts()
    assert after["child_store_c"] == before["child_store_c"]
    assert after["child_store_attr"] == before["child_store_attr"] + 1


def test_a_minus_two_pick_goes_through_the_descriptor():
    """A child with no AiNode row: R3's TypeError from the walk, after the
    store kept it (the descriptor's -2 path, never ref_store's)."""
    r = RandomAI()
    plain = _Plain()
    r.AddAI(plain)
    before = _h.aitree_list_counts()
    with pytest.raises(TypeError, match="no AiNode row"):
        ai_driver.tick_ai(r, 0.0)
    after = _h.aitree_list_counts()
    assert after["child_store_attr"] == before["child_store_attr"] + 1
    assert r._current_child is plain
    assert _dump(r)["ain_current_child"] == nc.REF_UNREPRESENTABLE


# ── review fixes (Task 3 review M1, M2) ───────────────────────────────────

class _Focus:
    """Records its focus hooks."""

    def __init__(self):
        self.lost = 0

    def LostFocus(self):
        self.lost += 1


class _PlainCarrier(PlainAI):
    """A non-Preprocessing node carrying `_preprocessing_instance` as a
    plain instance attribute (its class declares no such field)."""


def test_a_plain_preprocessing_instance_attribute_is_the_focus_instance():
    """Review M1: the focus instance is `getattr(node,
    "_preprocessing_instance", None)` (the oracle's read). On a node whose
    class does not declare the owned field the row has nothing to say, so
    the attribute answers, as it does in Python."""
    node, probe = _PlainCarrier(None, "carrier"), _Focus()
    node.__dict__["_preprocessing_instance"] = probe  # owned-guard: a plain attribute (M1)
    ai_driver._dispatch_lost_focus(node)
    assert probe.lost == 1
    pre, kept = PreprocessingAI(None, "pre"), _Focus()
    pre._preprocessing_instance = kept      # the owned field: the keep
    ai_driver._dispatch_lost_focus(pre)
    assert kept.lost == 1


class _Script:
    """A leaf script whose Update runs `then` once and counts calls."""

    def __init__(self, then=None):
        self.then = then
        self.calls = 0

    def Update(self):
        self.calls += 1
        if self.then is not None:
            then, self.then = self.then, None
            then()
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 0.0


class _Then:
    """An EvalFunc that runs `then` once (inside its eval_conditional op,
    the priority loop open) and reads DORMANT, so the scan goes on."""

    def __init__(self, then):
        self.then = then

    def __call__(self, *statuses):
        if self.then is not None:
            then, self.then = self.then, None
            then()
        return US_DORMANT


def _gate(then):
    g = ConditionalAI(None, "gate")
    g.AddCondition(TGCondition())
    g.SetEvaluationFunction(_Then(then))
    return g


def test_an_edit_then_a_rebind_in_one_op_keeps_the_edit_in_the_stash():
    """Review M2 (the oracle's documented blind spot): inside ONE op, with
    the priority loop open, an EvalFunc AddAIs a child (an EDIT: the list
    the loop holds grows) then RemoveAIByPriority REBINDS. Python's
    iterator goes on over the old list object, which holds the added
    child, so the loop reaches it: the stash holds the edited content."""
    root = PriorityListAI(None, "root")
    added = _leaf(_Script())

    def edit_then_rebind():
        root.AddAI(added, 5)            # (1, gate), (2, gone), (5, added)
        root.RemoveAIByPriority(2)      # a rebind: (1, gate), (5, added)
    gone = PlainAI(None, "gone")
    gone._status = US_DONE              # skipped by the loop
    root.AddAI(_gate(edit_then_rebind), 1)
    root.AddAI(gone, 2)
    before = _h.aitree_list_counts()["stashed"]
    ai_driver.tick_ai(root, 0.0)
    assert _h.aitree_list_counts()["stashed"] == before + 1
    assert added._script_instance.calls == 1      # reached from the stash
    assert [p for p, _c in root._ais] == [1, 5]


class _NoRow:
    """A member with no AiNode row."""


def test_a_minus_two_member_is_read_from_the_stash():
    """Review M2: after a rebind the diverged loop reads the old list from
    the stash; a member with no row there is the stashed side list's,
    which R3's TypeError names (as Python's loop meets it)."""
    root = PriorityListAI(None, "root")
    root.AddAI(_gate(lambda: root.RemoveAIByPriority(2)), 1)
    root.AddAI(_NoRow(), 2)
    before = _h.aitree_list_counts()["stashed"]
    with pytest.raises(TypeError, match="_NoRow"):
        ai_driver.tick_ai(root, 0.0)
    assert _h.aitree_list_counts()["stashed"] == before + 1


class _CountedTruth:
    """A method value that counts its truth tests."""

    def __init__(self):
        self.tests = 0

    def __bool__(self):
        self.tests += 1
        return True


def test_a_method_write_runs_its_truth_test_once():
    """Review M3: as MethodNameField did, one truth test per write."""
    pre, v = PreprocessingAI(), _CountedTruth()
    pre._preprocessing_method = v
    assert v.tests == 1
    assert pre._preprocessing_method is v
    assert _dump(pre)["ain_pre_method_truth"] == 1
