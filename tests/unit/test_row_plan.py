"""Per-class row plans and one init call per AI / condition row (native App
layer Stage 9+10 Task A3; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.2 A3,
§4.3).

Every ArtificialIntelligence node and TGCondition is given its row by ONE
host call, ``_h.ai_node_init(obj, ship)`` / ``_h.condition_init(obj)``, the
first statement of the base constructor: it makes the row, copies the
type's TEMPLATE (``native_combat.row_plan(cls, kind)``: the handler kind,
the stock-class bits, the hook kind, then every owned field's ``init=``
value as the old ``__init__`` chain assigned it), writes the ship ref and
sets the token and the handle. The exactness argument is: the plan inits
exactly the mirrored fields the old (pre-A3) constructors assigned, with
their values and types (``OLD_CHAIN_INITS``, written out from the old
source, independent of the plan); the C template's row and dict equal the
descriptor writes of those inits (``native_combat._init_by_assignment``,
the fallback), for every stock class; and the R3 vectors
(tests/unit/test_ai_row_init_vectors.py) replay unchanged.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import threading
import weakref

import pytest

import _dauntless_host as _h

from engine.appc import ai
from engine.appc import native_combat as nc
from engine.appc.ai import (ArtificialIntelligence, BuilderAI, ConditionalAI,
                            ConditionScript, PlainAI, PreprocessingAI,
                            PriorityListAI, RandomAI, SequenceAI, TGCondition)
from engine.appc.ships import ShipClass

AI_CLASSES = (ArtificialIntelligence, PlainAI, PriorityListAI, SequenceAI,
              RandomAI, PreprocessingAI, ConditionalAI, BuilderAI)
COND_CLASSES = (TGCondition, ConditionScript)


def _slot(o):
    return handle_of(o)


def _kind_of(cls):
    return "Condition" if issubclass(cls, TGCondition) else "AiNode"


def _make(cls, ship=None):
    if issubclass(cls, TGCondition):
        return cls()
    return cls(ship, "N")


def _row(o, ship=None):
    """o's row with handles and the process-wide child-list version as
    labels: comparable between two objects."""
    out = {}
    for k, v in _h.combat_dump(_slot(o)).items():
        if k == "ain_ais_version":
            v = "set" if v else 0
        elif k == "ain_ship":
            v = "ship" if ship is not None and v == _slot(ship) else v
        out[k] = v
    return out


def _row_keys(o):
    """The row bookkeeping the object's __dict__ carries (the owned fields'
    keeps and side lists; the handle lives in the native base) with value
    types."""
    return {k: type(v).__name__ for k, v in o.__dict__.items()
            if k.endswith("_keep") or k.endswith("_unnamed")}


# ── The plan ──────────────────────────────────────────────────────────────────

def test_the_hook_kinds_are_decided_per_type():
    for cls in AI_CLASSES:
        want = 1 if issubclass(cls, ConditionalAI) else 0
        assert nc.row_plan(cls, "AiNode").flags["ain_hook"] == want, cls
    assert nc.row_plan(TGCondition, "Condition").flags == {"cond_hook": 0}
    assert nc.row_plan(ConditionScript, "Condition").flags == {
        "cond_hook": 1}

    class OwnHook(PlainAI):
        def _on_activated(self):
            pass

    class OwnSetActive(TGCondition):
        def SetActive(self, *args):
            pass

    class Asks(ConditionalAI):
        def __getattribute__(self, name):
            return object.__getattribute__(self, name)

    assert nc.row_plan(OwnHook, "AiNode").flags["ain_hook"] == 2
    assert nc.row_plan(Asks, "AiNode").flags["ain_hook"] == 2
    assert nc.row_plan(OwnSetActive, "Condition").flags == {"cond_hook": 2}


def test_the_rows_carry_the_hook_kinds():
    assert _h.combat_dump(_slot(PlainAI()))["ain_hook"] == 0
    assert _h.combat_dump(_slot(ConditionalAI()))["ain_hook"] == 1
    assert _h.combat_dump(_slot(TGCondition()))["cond_hook"] == 0
    assert _h.combat_dump(_slot(ConditionScript()))["cond_hook"] == 1


def test_the_plan_lists_the_chains_owned_assignments_base_first():
    names = [n for n, _f, _v in nc.row_plan(BuilderAI, "AiNode").inits]
    # Base class first, each class's fields in declaration order (the
    # ship ref is the init call's own argument, not an init value).
    assert names == [
        "_status", "_has_focus", "_got_focus_called", "_next_update_time",
        "_is_active_in_tree", "_interruptable",
        "_last_preprocess_status", "_contained_ai",
        "_preprocessing_instance", "_preprocessing_method",
        "_activated", "_activation_failed"]
    seq = dict((n, v) for n, _f, v in nc.row_plan(SequenceAI, "AiNode").inits)
    assert seq["_current_index"] == 0 and type(seq["_current_index"]) is int
    assert seq["_loops_remaining"] == 1
    assert seq["_next_update_time"] == 0.0 and type(
        seq["_next_update_time"]) is float
    assert seq["_ais"] == ()
    cond = [n for n, _f, _v in nc.row_plan(ConditionScript, "Condition").inits]
    assert cond == ["_status", "_active", "_instance"]


def test_the_plan_is_cached_per_type():
    assert nc.row_plan(PlainAI, "AiNode") is nc.row_plan(PlainAI, "AiNode")


def test_only_the_kinds_with_an_init_rule_take_init():
    with pytest.raises(TypeError):
        nc.OwnedRef("AiNode", key="ain_contained", init=object())
    with pytest.raises(TypeError):
        nc.OwnedRefList("Condition", key="ain_conditions", init=(1,))
    with pytest.raises(TypeError):
        nc.OwnedKeptInstance("ain_pre_inst_set", "ain_pre_inst_addr",
                             init=object())


# ── One init call ─────────────────────────────────────────────────────────────

class _Recorder:
    def __init__(self, real):
        self._real = real
        self.calls = []

    def __getattr__(self, name):
        attr = getattr(self._real, name)
        if not callable(attr):
            return attr

        def call(*args):
            self.calls.append(name)
            return attr(*args)
        return call


# A construction's host calls: its ONE row init (Stage 9+10 Task A3), then
# its id (Task B6, native/src/host/ai_ids.h): an AI node's `ai_id_init` at
# the end of ArtificialIntelligence.__init__ (the old _allocate_id's place,
# spec §4.2 A3: id order unchanged); a condition's id inside its
# `condition_init` (right after the row, ids.allocate_id's place); a
# ConditionScript's `condition_script_id_bind` after super().__init__ (the
# old `_registry` store's place).
@pytest.mark.parametrize("cls", AI_CLASSES + COND_CLASSES)
def test_a_construction_is_its_row_init_and_its_id(monkeypatch, cls):
    _make(cls)                      # the plan, built at the first one
    rec = _Recorder(_h)
    monkeypatch.setattr(ai, "_h", rec)
    monkeypatch.setattr(nc, "_h", rec)
    _make(cls)
    if issubclass(cls, ConditionScript):
        want = ["condition_init", "condition_script_id_bind"]
    elif issubclass(cls, TGCondition):
        want = ["condition_init"]
    else:
        want = ["ai_node_init", "ai_id_init"]
    assert rec.calls == want


# What the OLD (pre-A3) constructor chain assigned to a mirrored field, per
# stock class, written out independently of `row_plan`: each `__init__`'s
# top-level `self.<name> = <value>` in engine/appc/ai.py at 90b7f78db (the
# commit before A3), followed through its `super().__init__` /
# `ArtificialIntelligence.__init__` call, kept where the name is a mirrored
# field of the class today (A3 review M3: an `init=` dropped or changed
# fails here, where comparing the template with `_init_by_assignment` could
# not see it, both reading `plan.inits`). Values as read back: the chain's
# `self._ais = []` reads `()` (OwnedChildList keeps a tuple). `_ship`, the
# init call's own argument, is test_the_ship_ref_and_its_keep's.
_AI_BASE = {"_interruptable": True, "_has_focus": False,
            "_got_focus_called": False,
            "_status": ArtificialIntelligence.US_ACTIVE,
            "_next_update_time": 0.0, "_is_active_in_tree": False}
_PRE = dict(_AI_BASE, _contained_ai=None, _preprocessing_method="",
            _preprocessing_instance=None,
            _last_preprocess_status=PreprocessingAI.PS_NORMAL)
_COND_BASE = {"_status": 0, "_active": False}
OLD_CHAIN_INITS = {
    ArtificialIntelligence: _AI_BASE,
    PlainAI: dict(_AI_BASE, _script_instance=None),
    PriorityListAI: dict(_AI_BASE, _ais=()),
    SequenceAI: dict(_AI_BASE, _ais=(), _current_index=0,
                     _loops_remaining=1, _skip_dormant=False),
    RandomAI: dict(_AI_BASE, _ais=(), _current_child=None),
    PreprocessingAI: _PRE,
    ConditionalAI: dict(_AI_BASE, _contained_ai=None,
                        _evaluation_function=None, _conditions=()),
    BuilderAI: dict(_PRE, _activated=False, _activation_failed=False),
    TGCondition: _COND_BASE,
    ConditionScript: dict(_COND_BASE, _instance=None),
}


@pytest.mark.parametrize("cls", AI_CLASSES + COND_CLASSES)
def test_the_plan_inits_are_the_old_chains_assignments(cls):
    """The exactness argument against the old chain (with the R3 vectors,
    tests/unit/test_ai_row_init_vectors.py): the plan inits exactly the
    names the old constructors assigned, and a constructed object reads
    each with the old value and type."""
    want = OLD_CHAIN_INITS[cls]
    plan = nc.row_plan(cls, _kind_of(cls))
    assert sorted(n for n, _f, _v in plan.inits) == sorted(want)
    built = _make(cls, ShipClass())
    for name, value in want.items():
        got = getattr(built, name)
        assert got == value and type(got) is type(value), name


@pytest.mark.parametrize("cls", AI_CLASSES + COND_CLASSES)
def test_the_c_template_equals_the_descriptor_writes(cls):
    """The C template's encoding: a constructed object's row and row
    bookkeeping equal what the descriptor writes of the SAME inits leave on
    a register()'d row (`_init_by_assignment`, the fallback). Both sides
    read `row_plan(cls).inits`, so this cannot tell whether those inits are
    the old chain's: test_the_plan_inits_are_the_old_chains_assignments
    and the R3 vectors do."""
    ship = ShipClass()
    ship.SetName("Plan")
    built = _make(cls, ship)
    by_hand = cls.__new__(cls)
    nc._init_by_assignment(by_hand, _kind_of(cls), ship if issubclass(
        cls, ArtificialIntelligence) else None)
    assert _row(built, ship) == _row(by_hand, ship)
    assert _row_keys(built) == _row_keys(by_hand)
    for name, _field, _value in nc.row_plan(cls, _kind_of(cls)).inits:
        a, b = getattr(built, name), getattr(by_hand, name)
        assert a == b and type(a) is type(b), name


def test_the_ship_ref_and_its_keep():
    ship = ShipClass()
    n = PlainAI(ship, "Ref")
    assert _h.combat_dump(_slot(n))["ain_ship"] == _slot(ship)
    assert n.GetShip() is ship and n.__dict__["_ship_keep"] is ship
    no_ship = PlainAI()
    assert _h.combat_dump(_slot(no_ship))["ain_ship"] == -1
    assert "_ship_keep" not in no_ship.__dict__
    other = object()                # no row: -2, kept
    odd = PlainAI(other)
    assert _h.combat_dump(_slot(odd))["ain_ship"] == nc.REF_UNREPRESENTABLE
    assert odd._ship is other


def test_a_subclass_with_an_extra_plain_attribute():
    class Extra(SequenceAI):
        def __init__(self, pShip=None, name=""):
            super().__init__(pShip, name)
            self.extra = 7

    e = Extra()
    assert e.extra == 7
    assert e._loops_remaining == 1 and e._interruptable is True
    assert _h.combat_dump(_slot(e))["ain_kind"] == 3
    assert nc.row_plan(Extra, "AiNode") is not nc.row_plan(
        SequenceAI, "AiNode")


def test_a_subclass_that_fills_its_dict_first_gets_the_same_row():
    """A plain attribute set before super().__init__: the dict is not
    empty at the init call, so the row is made by the old chain's writes
    (`_init_by_assignment`), with the same result."""
    class Early(PreprocessingAI):
        def __init__(self, pShip=None, name=""):
            self.early = 1
            super().__init__(pShip, name)

    a, b = Early(), PreprocessingAI()
    assert a.early == 1
    assert _row(a) == _row(b)
    assert _row_keys(a) == _row_keys(b)


@pytest.mark.parametrize("cls", (SequenceAI, PreprocessingAI, ConditionScript))
def test_a_constructor_run_again_overwrites_on_the_same_row(monkeypatch, cls):
    """A3 review M4: `__init__` run again on an object that has a row. Its
    dict is not empty, so the C init takes the fallback
    (`_init_by_assignment`), which does what the old chain's re-run did:
    register() returns early for an object with the handle (same handle, no
    second row), and every init value is assigned again over the row."""
    ship = ShipClass()
    obj = _make(cls, ship)
    h = _slot(obj)
    fresh = _make(cls, ship)
    for name, _f, _v in nc.row_plan(cls, _kind_of(cls)).inits:
        if name in ("_status", "_interruptable", "_loops_remaining",
                    "_preprocessing_method", "_active"):
            value = getattr(obj, name)
            setattr(obj, name, (not value) if type(value) is bool
                    else ("x" if type(value) is str else value + 2))
    assert _row(obj, ship) != _row(fresh, ship)
    rows_before = [hd for hd, _o in nc.row_objects()]
    taken = []
    real = nc._init_by_assignment

    def spy(*args):
        taken.append(args[0])
        return real(*args)
    monkeypatch.setattr(nc, "_init_by_assignment", spy)
    if issubclass(cls, TGCondition):
        obj.__init__()
    else:
        obj.__init__(ship, "N")
    assert taken == [obj]                       # the fallback made it
    assert _slot(obj) == h                      # the same row
    assert [hd for hd, _o in nc.row_objects()] == rows_before  # no new one
    assert _row(obj, ship) == _row(fresh, ship)
    assert _row_keys(obj) == _row_keys(fresh)
    for name, value in OLD_CHAIN_INITS[cls].items():
        got = getattr(obj, name)
        assert got == value and type(got) is type(value), name


def test_a_type_whose_init_never_runs_reads_the_row_defaults():
    """register() (the unpickling path, forget_rows' re-registration) makes
    a row with no template: the row's defaults, not the init values."""
    s = SequenceAI.__new__(SequenceAI)
    nc.register(s, "AiNode")
    assert s._interruptable is False            # the row's default
    p = PreprocessingAI.__new__(PreprocessingAI)
    nc.register(p, "AiNode")
    assert p._preprocessing_method is None
    assert _h.combat_dump(_slot(p))["ain_hook"] == 0     # the flags are pushed
    fresh = SequenceAI()
    assert fresh._interruptable is True
    assert PreprocessingAI()._preprocessing_method == ""


def test_a_hidden_field_class_raises_at_every_construction():
    class Hides(PlainAI):
        _status = 0                 # hides the owned field

    before = nc.row_objects()
    for _ in range(2):
        with pytest.raises(TypeError, match="hides mirrored fields"):
            Hides()
    assert nc.row_objects() == before


def test_a_construction_off_the_main_thread_raises_and_gives_no_row():
    out = {}

    def run():
        try:
            PlainAI()
        except BaseException as e:      # reported on the main thread
            out["error"] = e
    before = nc.row_objects()
    t = threading.Thread(target=run)
    t.start()
    t.join(10.0)
    assert isinstance(out.get("error"), RuntimeError), out
    assert "main thread" in str(out["error"])
    gc.collect()
    assert nc.row_objects() == before


def test_a_node_built_before_configure_has_the_init_values_after_it():
    nc._unconfigure()
    ship = ShipClass()
    s = SequenceAI(ship, "Early")
    c = ConditionScript()
    assert handle_of(s) is None
    nc.configure({})
    assert s._loops_remaining == 1 and s._interruptable is True
    assert s._ship is ship
    assert _h.combat_dump(_slot(s))["ain_hook"] == 0
    assert _h.combat_dump(_slot(c))["cond_hook"] == 1
    assert c._instance is None and c._active is False


def test_reset_lets_go_of_a_class_a_plan_saw():
    class Planned(PlainAI):
        pass

    Planned()
    ref = weakref.ref(Planned)
    del Planned
    nc.reset()
    _h.aitree_kind_cache_clear()    # the plan's kind_of (the test reset's)
    gc.collect()
    assert ref() is None


# ── The hooks and method flags the R3 projection cannot see (A2 review M1) ──
# R3's projection drops every row key Task A2 added, so the hook kinds, the
# focus / activate flags and the moved names' writes are pinned here,
# against today's per-class rules, for fresh rows and the FedAttack /
# NonFedAttack built trees.

def _want_ai_hook(cls):
    names = ("_on_activated", "_on_deactivated")
    if nc._class_attr(cls, "__getattribute__") is not nc._OBJECT_GETATTRIBUTE:
        return 2
    for k, owner in enumerate((ArtificialIntelligence, ConditionalAI)):
        if all(nc._class_attr(cls, n) is owner.__dict__[n] for n in names):
            return k
    return 2


def _want_cond_hook(cls):
    names = ("SetActive", "SetInactive")
    for k, owner in enumerate((TGCondition, ConditionScript)):
        if all(nc._class_attr(cls, n) is owner.__dict__[n] for n in names):
            return k
    return 2


def _focus_instance(n):
    """aitree's focus_instance_of: `_script_instance` when not None, else
    `_preprocessing_instance`."""
    inst = getattr(n, "_script_instance", None) if isinstance(
        n, PlainAI) else None
    if inst is None and isinstance(n, PreprocessingAI):
        inst = n._preprocessing_instance
    return inst


def _check_row_flags(o):
    row = _h.combat_dump(_slot(o))
    if isinstance(o, TGCondition):
        assert row["cond_hook"] == _want_cond_hook(type(o))
        assert row["cond_active"] == int(o._active)
        inst = o._instance if isinstance(o, ConditionScript) else None
        assert row["cond_inst_set"] == (inst is not None)
        assert row["cond_inst_addr"] == (0 if inst is None else id(inst))
        assert row["cond_inst_activate"] == nc._method_flag(inst, "Activate")
        assert row["cond_inst_deactivate"] == nc._method_flag(
            inst, "Deactivate")
        return
    assert row["ain_hook"] == _want_ai_hook(type(o))
    focus = _focus_instance(o)
    assert row["ain_focus_got"] == nc._method_flag(focus, "GotFocus")
    assert row["ain_focus_lost"] == nc._method_flag(focus, "LostFocus")
    script = o._script_instance if isinstance(o, PlainAI) else None
    assert row["ain_script_inst_set"] == (script is not None)
    assert row["ain_script_inst_addr"] == (0 if script is None else id(script))


@pytest.mark.parametrize("cls", AI_CLASSES + COND_CLASSES)
def test_a_fresh_rows_hook_and_flags_follow_the_class_rules(cls):
    _check_row_flags(_make(cls, ShipClass()))


def test_the_template_writes_the_moved_names_where_the_old_chain_did():
    """`_script_instance` (PlainAI's constructor), `_active` (TGCondition's)
    and `_instance` (ConditionScript's): the old constructors assigned them
    exactly there, so the plans write them exactly there."""
    for cls in AI_CLASSES + COND_CLASSES:
        names = {n for n, _f, _v in nc.row_plan(cls, _kind_of(cls)).inits}
        assert ("_script_instance" in names) == issubclass(cls, PlainAI), cls
        assert ("_active" in names) == issubclass(cls, TGCondition), cls
        assert ("_instance" in names) == issubclass(cls, ConditionScript), cls
    for cls, name in ((PlainAI, "_script_instance"),
                      (TGCondition, "_active"), (ConditionScript, "_instance")):
        value = dict((n, v) for n, _f, v in nc.row_plan(
            cls, _kind_of(cls)).inits)[name]
        assert value is (False if name == "_active" else None)


def test_a_never_assigned_moved_name_reads_the_rows_default():
    """While the row lives an unassigned kept instance reads None and
    `_active` False (presence 0 / the row's 0), never AttributeError: the
    R3 projection's absent applies only to its pre-A2 shape."""
    p = PlainAI.__new__(PlainAI)
    nc.register(p, "AiNode")
    c = ConditionScript.__new__(ConditionScript)
    nc.register(c, "Condition")
    assert p._script_instance is None
    assert c._instance is None and c._active is False


@pytest.fixture
def _game():
    import App
    from engine.core.game import Game, Episode, Mission, _set_current_game
    from tests.helpers import sdk_ai_world
    mission = Mission()
    mission.SetScript("tests.unit.test_row_plan")
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    App.g_kSetManager._sets.clear()
    yield
    sdk_ai_world.retire_previous_side()
    _set_current_game(None)
    App.g_kSetManager._sets.clear()


@pytest.mark.parametrize("module", ("AI.Compound.FedAttack",
                                    "AI.Compound.NonFedAttack"))
def test_a_built_trees_hooks_and_flags_follow_the_class_rules(_game, module):
    import importlib
    from engine.appc import ai_driver
    from tests.helpers import sdk_ai_world
    sdk_ai_world.retire_previous_side()
    (ours,), _target = sdk_ai_world.world()
    tree = importlib.import_module(module).CreateAI(ours, "Target")
    ai_driver._activate_builder(tree)
    nodes = tree.GetAllAIsInTree()
    conds = [c for n in nodes if isinstance(n, ConditionalAI)
             for c in n._conditions]
    kinds = {type(o).__name__ for o in nodes + conds}
    assert {"PlainAI", "ConditionalAI", "PreprocessingAI",
            "ConditionScript"} <= kinds, kinds
    assert any(_focus_instance(n) is not None for n in nodes)
    assert any(c._instance is not None for c in conds)
    for o in nodes + conds:
        _check_row_flags(o)
    # Not vacuous: the trees hold instances with each kind of flag.
    got = {_h.combat_dump(_slot(n))["ain_focus_got"] for n in nodes}
    lost = {_h.combat_dump(_slot(n))["ain_focus_lost"] for n in nodes}
    act = {_h.combat_dump(_slot(c))["cond_inst_activate"] for c in conds}
    assert got == {0, 1} and lost == {0, 1}, (got, lost)
    # FedAttack's conditions include ConditionTimer (an Activate); none of
    # NonFedAttack's defines one.
    assert act == ({0, 1} if module.endswith(".FedAttack") else {0}), act
    del tree, nodes, conds
