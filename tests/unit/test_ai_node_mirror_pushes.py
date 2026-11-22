"""The AI tree's links and flags are written into rows (native App layer
Stage 5c Task 3, spec
docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
§1 rows 3-4, R2, R7, R11; plan rulings P10, P16), and since Stage 7c Task 3
the row OWNS them (spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§2 rows 10-26, §5, §8.2): nothing is in ``__dict__`` while the row lives,
and every write is an owned write.

Pinned here: every App mutator's row effect; the `_ais` version (spec
§5.2): AddAI, Sequence RemoveAI and RemoveAIByIndex are EDITS (the version
kept), PriorityList RemoveAI, RemoveAIByPriority and an assignment are
REBINDS (a fresh one); malformed values refused (TypeError) and counted in
``setter_refusals()``, the row unchanged; ``ShipClass._ai`` writes the
root's handle and ``has_ai`` together (P10); a tree built before configure
is pushed at go-live; and the mirror audit stays clean over the 33 SDK
trees (the AI fields are owned: it has nothing of theirs to compare).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import _dauntless_host as _h

import App
from engine.appc import ai_driver
from engine.appc import ai_teardown
from engine.appc import native_combat
from engine.appc.ai import (BuilderAI, ConditionalAI, PlainAI,
                            PreprocessingAI, PriorityListAI, RandomAI,
                            SequenceAI, TGCondition)
from tests.helpers import sdk_ai_world
from tests.helpers import ai_fields


def slot(o) -> int:
    return handle_of(o)


def read(o, key):
    return _h.combat_dump(slot(o))[key]


def ids(o, key):
    return read(o, key)


def version(o):
    return read(o, "ain_ais_version")


def _ship():
    from engine.appc.ships import ShipClass
    return ShipClass()


def _refused(o, name, bad):
    """Writing `bad` raises TypeError and changes nothing (the read and the
    record; the member write, C runtime phase 2 Task 17)."""
    was, row = repr(ai_fields.attr(o, name)), repr(_h.combat_dump(slot(o)))
    with pytest.raises(TypeError):
        ai_fields.put(o, name, bad)
    assert repr(ai_fields.attr(o, name)) == was
    assert repr(_h.combat_dump(slot(o))) == row


# ── the child lists (R7; spec §5) ─────────────────────────────────────────

def test_priority_add_ai_writes_sorted_handles_and_keeps_the_version():
    p = PriorityListAI()
    a, b = PlainAI(), PlainAI()
    v = version(p)
    p.AddAI(a, 2)
    p.AddAI(b, 1)
    assert ids(p, "ain_ais") == [slot(b), slot(a)]
    assert ids(p, "ain_ais_priority") == [1, 2]
    assert ai_fields.attr(p, "_ais") == ((1, b), (2, a))
    assert version(p) == v                  # an edit


def test_priority_remove_ai_rebinds_and_takes_a_new_version():
    p = PriorityListAI()
    a, b = PlainAI(), PlainAI()
    p.AddAI(a, 2)
    p.AddAI(b, 1)
    v = version(p)
    p.RemoveAI(a)
    assert ids(p, "ain_ais") == [slot(b)]
    assert ids(p, "ain_ais_priority") == [1]
    assert version(p) not in (0, v)


def test_priority_remove_by_priority_rebinds():
    p = PriorityListAI()
    a, b = PlainAI(), PlainAI()
    p.AddAI(a, 2)
    p.AddAI(b, 1)
    v = version(p)
    p.RemoveAIByPriority(1)
    assert ids(p, "ain_ais") == [slot(a)]
    assert ids(p, "ain_ais_priority") == [2]
    assert version(p) not in (0, v)


def test_an_assignment_rebinds():
    s = SequenceAI()
    a = PlainAI()
    v = version(s)
    ai_fields.set(s, "_ais", [a])
    assert ids(s, "ain_ais") == [slot(a)]
    assert version(s) not in (0, v)


def test_sequence_add_remove_and_remove_by_index_are_edits():
    s = SequenceAI()
    a, b = PlainAI(), PlainAI()
    v = version(s)
    s.AddAI(a)
    s.AddAI(b)
    assert ids(s, "ain_ais") == [slot(a), slot(b)]
    s.RemoveAI(a)
    assert ids(s, "ain_ais") == [slot(b)]
    s.RemoveAIByIndex(0)
    assert ids(s, "ain_ais") == []
    assert ai_fields.attr(s, "_ais") == ()
    # Every one of them edits in place: the list keeps its version.
    assert version(s) == v
    # A Sequence's entries carry no priorities.
    assert ids(s, "ain_ais_priority") == []


def test_sequence_remove_of_a_missing_member_writes_nothing():
    s = SequenceAI()
    a = PlainAI()
    s.AddAI(a)
    row = repr(_h.combat_dump(slot(s)))
    s.RemoveAI(PlainAI())
    s.RemoveAIByIndex(5)
    assert repr(_h.combat_dump(slot(s))) == row


def test_random_add_ai_is_an_edit():
    r = RandomAI()
    a = PlainAI()
    v = version(r)
    r.AddAI(a)
    assert ids(r, "ain_ais") == [slot(a)]
    assert ai_fields.attr(r, "_untried") == [a]
    assert version(r) == v


def test_every_node_has_its_own_version():
    seen = {version(n) for n in (PriorityListAI(), SequenceAI(), RandomAI(),
                                 PlainAI())}
    assert 0 not in seen and len(seen) == 4


def test_random_get_ais_is_a_copy():                    # Task 3 review i5
    """As PriorityListAI's: an edit of the returned list cannot reach the
    node's owned `_ais`."""
    r = RandomAI()
    a, b = PlainAI(), PlainAI()
    r.AddAI(a)
    got = r.GetAIs()
    assert got == [a]
    got.append(b)
    assert ai_fields.attr(r, "_ais") == (a,) and ids(r, "ain_ais") == [slot(a)]


@pytest.mark.parametrize("entry", [
    lambda a: (True, a),            # a bool priority is not an exact int
    lambda a: (2**70, a),           # nor one the int64 row cannot hold
    lambda a: ("x", a),
    lambda a: (1, a, 0),            # a 3-tuple
    lambda a: [1, a],               # a list, not a tuple
])
def test_a_malformed_priority_entry_is_refused(entry):
    p = PriorityListAI()
    p.AddAI(PlainAI(), 0)
    _refused(p, "_ais", [(0, PlainAI()), entry(PlainAI())])


def test_a_child_list_that_is_not_iterable_is_refused():
    _refused(SequenceAI(), "_ais", 5)
    _refused(PriorityListAI(), "_ais", None)


@pytest.mark.parametrize("member", [None, object(), (1, "pair")])
def test_a_sequence_member_that_is_not_a_node_is_minus_two_and_kept(member):
    s = SequenceAI()
    a = PlainAI()
    ai_fields.set(s, "_ais", [a, member])
    assert ids(s, "ain_ais") == [slot(a), native_combat.REF_UNREPRESENTABLE]
    assert ai_fields.attr(s, "_ais") == (a, member) and ai_fields.attr(s, "_ais")[1] is member


def test_a_priority_member_with_no_row_is_minus_two():
    p = PriorityListAI()
    a, plain = PlainAI(), object()
    ai_fields.set(p, "_ais", [(0, a), (1, plain)])
    assert ids(p, "ain_ais") == [slot(a), native_combat.REF_UNREPRESENTABLE]
    assert ids(p, "ain_ais_priority") == [0, 1]
    assert ai_fields.attr(p, "_ais")[1][1] is plain


def test_add_ai_with_an_int_priority_never_refuses():
    p = PriorityListAI()
    p.AddAI(PlainAI(), 2.0)                 # AddAI's int(priority)
    p.AddAI(PlainAI(), True)
    assert ids(p, "ain_ais_priority") == [1, 2]
    assert native_combat.setter_refusals().get("_ais", 0) == 0


# ── conditions ───────────────────────────────────────────────────────────────

def test_add_condition_writes_condition_handles():
    c = ConditionalAI()
    t, u = TGCondition(), TGCondition()
    c.AddCondition(t)
    assert ids(c, "ain_conditions") == [slot(t)]
    c.AddCondition(u)
    assert ids(c, "ain_conditions") == [slot(t), slot(u)]
    assert ai_fields.attr(c, "_conditions") == (t, u)


@pytest.mark.parametrize("value,stored", [(1, 1), (True, 1), (2.0, 2),
                                          (-3, -3)])
def test_condition_status_is_the_rows_int(value, stored):
    t = TGCondition()
    ai_fields.set(t, "_status", value)
    assert read(t, "cond_status") == stored
    assert ai_fields.attr(t, "_status") == stored and type(ai_fields.attr(t, "_status")) is int


def test_set_status_writes_the_condition_status():
    t = TGCondition()
    assert read(t, "cond_status") == 0
    t.SetStatus(1)
    assert read(t, "cond_status") == 1
    t.SetStatus(-3)
    assert read(t, "cond_status") == -3


@pytest.mark.parametrize("bad", [2.5, 2**70, "1", None])
def test_a_condition_status_the_row_cannot_hold_is_refused(bad):
    t = TGCondition()
    t.SetStatus(2)
    _refused(t, "_status", bad)


# ── single references ────────────────────────────────────────────────────────

def test_set_contained_and_current_child_write_the_row():
    pre = PreprocessingAI()
    a = PlainAI()
    pre.SetContainedAI(a)
    assert read(pre, "ain_contained") == slot(a)
    pre.SetContainedAI(None)
    assert read(pre, "ain_contained") == -1
    c = ConditionalAI()
    c.SetContainedAI(a)
    assert read(c, "ain_contained") == slot(a)
    r = RandomAI()
    assert read(r, "ain_current_child") == -1
    ai_fields.set(r, "_current_child", a)
    assert read(r, "ain_current_child") == slot(a)
    assert ai_fields.attr(r, "_current_child") is a


def test_the_node_ship_writes_its_object_handle():
    ship = _ship()
    n = PlainAI(ship)
    assert read(n, "ain_ship") == slot(ship)
    assert read(PlainAI(), "ain_ship") == -1
    plain = object()
    ai_fields.set(n, "_ship", plain)
    assert read(n, "ain_ship") == native_combat.REF_UNREPRESENTABLE
    assert n.GetShip() is plain             # kept, read back as itself


# ── scalar flags ─────────────────────────────────────────────────────────────

def test_the_scalar_flags_write_the_row():
    n = PlainAI()
    assert read(n, "ain_interruptable") == 1
    n.SetInterruptable(0)
    assert read(n, "ain_interruptable") == 0
    assert ai_fields.attr(n, "_interruptable") is False
    s = SequenceAI()
    assert read(s, "ain_skip_dormant") == 0
    s.SetSkipDormant(1)
    assert read(s, "ain_skip_dormant") == 1
    ai_fields.set(s, "_skip_dormant", 7)  # a truth: the row holds a bool
    assert read(s, "ain_skip_dormant") == 1 and ai_fields.attr(s, "_skip_dormant") is True
    b = BuilderAI()
    assert (read(b, "ain_activated"), read(b, "ain_activation_failed")) == \
        (0, 0)
    ai_fields.set(b, "_activated", True)
    ai_fields.set(b, "_activation_failed", True)
    assert (read(b, "ain_activated"), read(b, "ain_activation_failed")) == \
        (1, 1)


def test_a_raising_flag_truth_raises_at_the_write_and_stores_nothing():
    class Bad:
        def __bool__(self):
            raise ZeroDivisionError("bad truth")
    n = PlainAI()
    with pytest.raises(ZeroDivisionError):
        ai_fields.set(n, "_interruptable", Bad())
    assert ai_fields.attr(n, "_interruptable") is True
    assert read(n, "ain_interruptable") == 1


# ── the preprocessor and the EvalFunc (kept) ─────────────────────────────────

class _WithDamageEvent:
    def DamageEvent(self, evt):
        pass

    def Update(self, dt):
        return 0


class _Plain:
    def Update(self, dt):
        return 0


def test_preprocessing_instance_records_presence_address_and_damage_event():
    pre = PreprocessingAI()
    assert (read(pre, "ain_pre_inst_set"), read(pre, "ain_pre_inst_addr"),
            read(pre, "ain_pre_inst_damage_event")) == (0, 0, 0)
    pre.SetPreprocessingMethod(_WithDamageEvent(), "Update")
    assert read(pre, "ain_pre_inst_set") == 1
    assert read(pre, "ain_pre_inst_damage_event") == 1
    assert read(pre, "ain_pre_inst_addr") == id(pre._preprocessing_instance)
    pre.SetPreprocessingMethod(_Plain(), "Update")
    assert read(pre, "ain_pre_inst_damage_event") == 0
    assert read(pre, "ain_pre_inst_addr") == id(pre._preprocessing_instance)


def test_an_instance_level_damage_event_is_not_the_class_flag():
    inst = _Plain()
    inst.DamageEvent = lambda evt: None
    pre = PreprocessingAI()
    ai_fields.set(pre, "_preprocessing_instance", inst)
    assert read(pre, "ain_pre_inst_damage_event") == 0


def test_preprocessing_method_records_set_truth_and_a_stable_id():
    pre, q = PreprocessingAI(), PreprocessingAI()
    ai_fields.set(pre, "_preprocessing_method", "Update")
    i1 = read(pre, "ain_pre_method_id")
    assert (read(pre, "ain_pre_method_set"),
            read(pre, "ain_pre_method_truth")) == (1, 1)
    ai_fields.set(q, "_preprocessing_method", "Update")
    assert read(q, "ain_pre_method_id") == i1
    ai_fields.set(q, "_preprocessing_method", "Other")
    assert read(q, "ain_pre_method_id") != i1
    ai_fields.set(pre, "_preprocessing_method", "")
    assert (read(pre, "ain_pre_method_set"),
            read(pre, "ain_pre_method_truth")) == (1, 0)
    ai_fields.set(pre, "_preprocessing_method", None)
    assert (read(pre, "ain_pre_method_set"),
            read(pre, "ain_pre_method_truth"),
            read(pre, "ain_pre_method_id")) == (0, 0, -1)


def test_a_method_that_is_not_a_str_has_no_id():
    pre = PreprocessingAI()
    ai_fields.set(pre, "_preprocessing_method", 5)
    assert read(pre, "ain_pre_method_id") == -1
    assert read(pre, "ain_pre_method_truth") == 1
    assert pre._preprocessing_method == 5


def test_a_raising_method_truth_raises_and_writes_nothing():
    class Bad:
        def __bool__(self):
            raise ZeroDivisionError("bad truth")
    pre = PreprocessingAI()
    ai_fields.set(pre, "_preprocessing_method", "Update")
    row = repr(_h.combat_dump(slot(pre)))
    with pytest.raises(ZeroDivisionError):
        ai_fields.set(pre, "_preprocessing_method", Bad())
    assert pre._preprocessing_method == "Update"
    assert repr(_h.combat_dump(slot(pre))) == row


def test_evaluation_function_records_presence_and_address():
    c = ConditionalAI()
    assert (read(c, "ain_eval_fn_set"), read(c, "ain_eval_fn_addr")) == (0, 0)

    def f(*statuses):
        return 1
    c.SetEvaluationFunction(f)
    assert read(c, "ain_eval_fn_set") == 1
    assert read(c, "ain_eval_fn_addr") == id(f)
    c.SetEvaluationFunction(None)
    assert (read(c, "ain_eval_fn_set"), read(c, "ain_eval_fn_addr")) == (0, 0)


def test_teardown_drops_the_preprocessing_instance_through_the_row():
    ship = _ship()
    pre = PreprocessingAI(ship)
    pre.SetPreprocessingMethod(_Plain(), "Update")
    ship.SetAI(pre)
    ai_teardown.tear_down(ship)
    assert pre._preprocessing_instance is None
    assert "_preprocessing_instance_keep" not in pre.__dict__
    assert (read(pre, "ain_pre_inst_set"), read(pre, "ain_pre_inst_addr")) \
        == (0, 0)


# ── the ship's root (R11, P10) ───────────────────────────────────────────────

def test_set_ai_and_clear_ai_write_ai_root_and_has_ai():
    ship = _ship()
    a = PlainAI(ship)
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (-1, 0)
    ship.SetAI(a)
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (slot(a), 1)
    ship._ai = object()
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (-2, 1)
    ship.ClearAI()
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (-1, 0)


def test_the_root_write_sets_the_ref_then_has_ai(monkeypatch):
    """Task 3 review i2's pin, as an owned write (Stage 7c): one write of
    `_ai` is the OwnedRef's ref store, then `has_ai`."""
    ship = _ship()
    a = PlainAI(ship)
    seen = []
    real_ref, real_i = native_combat._h.combat_set_ref, \
        native_combat._h.combat_set_i

    def set_ref(h, f, v):
        seen.append(("ref", h, f))
        return real_ref(h, f, v)

    def set_i(h, f, v):
        seen.append(("i", h, f))
        return real_i(h, f, v)
    monkeypatch.setattr(_h, "combat_set_ref", set_ref)
    monkeypatch.setattr(_h, "combat_set_i", set_i)
    ship.SetAI(a)
    fid = native_combat._fid
    assert [s for s in seen if s[1] == slot(ship)] == [
        ("ref", slot(ship), fid("ai_root")), ("i", slot(ship), fid("has_ai"))]


# ── before configure, and the walk's own writes ──────────────────────────────

def test_a_tree_built_before_configure_is_pushed_at_go_live():
    native_combat.reset()
    ship = _ship()
    p = PriorityListAI(ship)
    a = PlainAI(ship)
    p.AddAI(a, 3)
    ship.SetAI(p)
    native_combat.configure({})
    assert ids(p, "ain_ais") == [slot(a)]
    assert ids(p, "ain_ais_priority") == [3]
    assert version(p) != 0
    assert read(p, "ain_ship") == slot(ship)
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (slot(p), 1)
    for name in ("_ais", "_ship"):
        assert name not in p.__dict__, name
    assert "_ai" not in ship.__dict__  # owned-guard: the owned invariant


def test_the_walk_writes_a_random_pick():
    r = RandomAI()
    a = PlainAI()
    r.AddAI(a)
    ai_fields.set(a, "_script_instance", _Plain())
    ai_driver.tick_ai(r, 0.0)
    assert ai_fields.attr(r, "_current_child") is a
    assert read(r, "ain_current_child") == slot(a)


# ── the audit over the 33 SDK trees ──────────────────────────────────────────

@pytest.fixture
def _game():
    from engine.core.game import Game, Episode, Mission, _set_current_game
    mission = Mission()
    mission.SetScript("tests.unit.test_ai_node_mirror_pushes")
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    sdk_ai_world.retire_previous_side()
    yield
    sdk_ai_world.retire_previous_side()
    _set_current_game(None)
    App.g_kSetManager._sets.clear()


def test_the_audit_is_clean_over_the_33_sdk_trees(_game):
    """The mirror audit compares the fields Python still mirrors; the AI
    node fields are owned since Stage 7c Task 3 (the row the only copy), so
    the audit has nothing of theirs to compare and must stay clean while
    the 33 SDK trees walk. Each root's handle is the ship's ai_root."""
    from engine.appc.time_slice import g_kAIManager
    from tests.helpers.motion_stage import step_motion
    from tests.helpers.sdk_ai_world import CASES
    native_combat.configure({"DAUNTLESS_NATIVE_AUDIT": "1"})
    assert native_combat.audit_enabled()
    g_kAIManager.clear()
    names = sorted(CASES)
    assert len(names) == 33
    ships, target = sdk_ai_world.world(target_y=400.0, n_ships=len(names))
    for ship, name in zip(ships, names):
        ship.SetAI(CASES[name](ship, target))
    for ship in ships:
        assert read(ship, "ai_root") == slot(ship.GetAI())
        assert "_ai" not in ship.__dict__  # owned-guard: the owned invariant
    native_combat.audit_failures().clear()
    for i in range(60):
        ai_driver.tick_all_ai((i + 1) / 60.0)
        for s in ships + [target]:
            step_motion(s, 1.0 / 60.0)
    native_combat.audit_mirror()
    assert native_combat.audit_failures() == []
    nodes = [n for s in ships if s.GetAI() is not None
             for n in s.GetAI().GetAllAIsInTree()]
    # The record members (C runtime phase 2 Task 17; the kept instances,
    # method and EvalFunc are instance-dict slots).
    owned = {"_ship", "_interruptable", "_ais", "_skip_dormant",
             "_current_child", "_contained_ai", "_conditions",
             "_activated", "_activation_failed", "_status"}
    for n in nodes:
        assert not owned & set(n.__dict__), (type(n).__name__,
                                             owned & set(n.__dict__))
