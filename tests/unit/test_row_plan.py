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
fills its dict first, the off-main refusal and the class release.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import threading
import weakref

import pytest

import _dauntless_host as _h

from engine.appc import ai
from engine.appc import native_combat as nc
from tests.helpers import method_flag_oracle as oracle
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
    assert _h.combat_dump(_slot(PlainAI()))["ain_hook"] == 0
    assert _h.combat_dump(_slot(ConditionalAI()))["ain_hook"] == 1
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


# ── The hooks and method flags the R3 projection cannot see (A2 review M1) ──
# R3's projection drops every row key Task A2 added, so the hook kinds, the
# focus / activate flags and the moved names' writes are pinned here,
# against today's per-class rules, for fresh rows and the FedAttack /
# NonFedAttack built trees.

def _want_ai_hook(cls):
    names = ("_on_activated", "_on_deactivated")
    if oracle._class_attr(cls, "__getattribute__") is not oracle._OBJECT_GETATTRIBUTE:
        return 2
    for k, owner in enumerate((ArtificialIntelligence, ConditionalAI)):
        if all(oracle._class_attr(cls, n) is owner.__dict__[n] for n in names):
            return k
    return 2


def _want_cond_hook(cls):
    names = ("SetActive", "SetInactive")
    for k, owner in enumerate((TGCondition, ConditionScript)):
        if all(oracle._class_attr(cls, n) is owner.__dict__[n] for n in names):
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
        assert row["cond_inst_activate"] == oracle._method_flag(inst, "Activate")
        assert row["cond_inst_deactivate"] == oracle._method_flag(
            inst, "Deactivate")
        return
    assert row["ain_hook"] == _want_ai_hook(type(o))
    focus = _focus_instance(o)
    assert row["ain_focus_got"] == oracle._method_flag(focus, "GotFocus")
    assert row["ain_focus_lost"] == oracle._method_flag(focus, "LostFocus")
    script = o._script_instance if isinstance(o, PlainAI) else None
    assert row["ain_script_inst_set"] == (script is not None)
    assert row["ain_script_inst_addr"] == (0 if script is None else id(script))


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

