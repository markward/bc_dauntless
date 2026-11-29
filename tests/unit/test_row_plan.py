"""Every AI node's and condition's native record at construction (C runtime
phase 2 Task 17; before it, native App layer Stage 9+10 Task A3's per-class
row plans, deleted with the descriptors).

The record is made by the class's C ``__init__`` (native/src/host/
ai_native_objects.h make_node / make_condition): the handler kind, the
stock-class bits and the hook kind decided for the type, every member at
the value the old (pre-A3) ``__init__`` chain assigned (``OLD_CHAIN_INITS``,
written out from the old source), the ship reference and its keep. This
file pins those values class by class (``test_a_fresh_record_holds_the_old_
chains_inits``: with tests/helpers/p2_ai_scenes.py's ``fresh`` cases, the
behaviour replacement of the retired representation vector
``ai_row_init_vectors``), the hook kinds, the ship keep, a subclass that
fills its dict first, the off-main refusal, the class release and, on a
built stock tree, every record's hook kind and instance flags.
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
from tests.helpers import ai_fields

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

def test_the_rows_carry_the_hook_kinds():
    # (A node row's ain_hook is deleted, T20 slice 20-G5b decision G5-3:
    # nothing read it; its kind's ConditionalAI bit, ain_isa, says it.)
    assert "ain_hook" not in _h.combat_dump(_slot(PlainAI()))
    assert _h.combat_dump(_slot(TGCondition()))["cond_hook"] == 0
    assert _h.combat_dump(_slot(ConditionScript()))["cond_hook"] == 1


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


@pytest.mark.parametrize("cls", AI_CLASSES + COND_CLASSES,
                         ids=lambda c: c.__name__)
def test_a_fresh_record_holds_the_old_chains_inits(cls):
    """The C __init__'s record holds exactly what the old constructor chain
    assigned to the fields that are members (or slots) of the class today,
    with their values AND types, and nothing it did not: the member set of
    the class is OLD_CHAIN_INITS's keys plus the fields the chain left
    unassigned (`_ship`, `_paused`, `_name`, the root lists, the untried
    pool, the loop count and flags)."""
    o = _make(cls)
    want = OLD_CHAIN_INITS[cls]
    for name, value in want.items():
        got = ai_fields.attr(o, name)
        assert got == value and type(got) is type(value), (cls.__name__, name, got)
    members = set(ai_fields.fields(o))
    unassigned = {"_ship", "_paused", "_name", "_untried", "_loop_count",
                  "_reset_if_interrupted", "_double_check_all_done"}
    slots = {"_script_instance", "_preprocessing_instance",
             "_preprocessing_method", "_evaluation_function", "_instance"}
    assert members - set(want) <= unassigned | slots, (
        cls.__name__, sorted(members - set(want) - unassigned))
    assert set(want) - slots <= members, (cls.__name__, sorted(set(want) - members))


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
    assert ai_fields.attr(odd, "_ship") is other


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



# ── A built tree's records: the hook kinds and the instance flags ────────────
# A fresh record's are pinned above (test_the_rows_carry_the_hook_kinds), by
# tests/unit/test_ai_node_rows.py's test_conditions_have_a_condition_row and
# by tests/unit/test_stage910_method_flags.py's *_lives_in_the_row tests;
# here every record of a stock tree the SDK built and activated.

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


def _focus_instance(n):
    """aitree's focus_instance_of: `_script_instance` when not None, else
    `_preprocessing_instance`."""
    inst = n._script_instance if isinstance(n, PlainAI) else None
    if inst is None and isinstance(n, PreprocessingAI):
        inst = n._preprocessing_instance
    return inst


def _flag(value, name):
    """The C method flag (ai_mutators.cc `method_flag`)."""
    return _h._test_method_flags(value, name)[0]


@pytest.mark.parametrize("module", ("AI.Compound.FedAttack",
                                    "AI.Compound.NonFedAttack"))
def test_a_built_trees_hook_kinds_and_flags_follow_its_instances(
        _game, module):
    """A condition's hook is its kind's (TGCondition 0, ConditionScript 1)
    and its instance's presence, address and Activate / Deactivate flags are
    its `_instance`'s; a node's focus flags are its focus instance's and its
    script instance's presence and address its `_script_instance`'s."""
    import importlib
    from engine.appc import ai_driver
    from tests.helpers import sdk_ai_world
    sdk_ai_world.retire_previous_side()
    (ours,), _target = sdk_ai_world.world()
    tree = importlib.import_module(module).CreateAI(ours, "Target")
    ai_driver._activate_builder(tree)
    nodes = tree.GetAllAIsInTree()
    conds = [c for n in nodes if isinstance(n, ConditionalAI)
             for c in n.GetConditions()]
    kinds = {type(o).__name__ for o in nodes + conds}
    assert {"PlainAI", "ConditionalAI", "PreprocessingAI",
            "ConditionScript"} <= kinds, kinds
    for c in conds:
        row = _h.combat_dump(_slot(c))
        inst = c._instance if isinstance(c, ConditionScript) else None
        assert row["cond_hook"] == (1 if isinstance(c, ConditionScript)
                                    else 0), c
        assert row["cond_inst_set"] == (inst is not None), c
        assert row["cond_inst_addr"] == (0 if inst is None else id(inst)), c
        assert row["cond_inst_activate"] == _flag(inst, "Activate"), c
        assert row["cond_inst_deactivate"] == _flag(inst, "Deactivate"), c
    for n in nodes:
        row = _h.combat_dump(_slot(n))
        focus = _focus_instance(n)
        assert row["ain_focus_got"] == _flag(focus, "GotFocus"), n
        assert row["ain_focus_lost"] == _flag(focus, "LostFocus"), n
        if isinstance(n, PlainAI):
            script = n._script_instance
            assert row["ain_script_inst_set"] == (script is not None), n
            assert row["ain_script_inst_addr"] == (
                0 if script is None else id(script)), n
    # Not vacuous: the trees hold instances with each kind of flag.
    assert any(_focus_instance(n) is not None for n in nodes)
    assert any(c._instance is not None for c in conds)
    got = {_h.combat_dump(_slot(n))["ain_focus_got"] for n in nodes}
    lost = {_h.combat_dump(_slot(n))["ain_focus_lost"] for n in nodes}
    act = {_h.combat_dump(_slot(c))["cond_inst_activate"] for c in conds}
    assert got == {0, 1} and lost == {0, 1}, (got, lost)
    # FedAttack's conditions include ConditionTimer (an Activate); none of
    # NonFedAttack's defines one.
    assert act == ({0, 1} if module.endswith(".FedAttack") else {0}), act
    del tree, nodes, conds
