"""The AI tree's links and flags are mirrored into rows (native App layer
Stage 5c Task 3; spec
docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
§1 rows 3-4, R2, R7, R11; plan rulings P10, P14, P16).

A node field only Python writes but the walk reads is MIRRORED: the
``__dict__`` stays the truth and every write pushes into the row. The
in-place list mutators (``AddAI`` / ``RemoveAI`` / ``RemoveAIByIndex`` /
``AddCondition``) push after their edit, so a list edited in place keeps its
identity (``ain_ais_list_id``) while a rebinding mutator pushes a new one
(R7). ``ShipClass._ai`` pushes the root's handle and ``has_ai`` together
(P10). A condition's ``_status`` carries an exact-int flag (P14). The walk
itself still reads these fields through Python (Task 3 changes no walk
logic); the audit holds every row equal to its object over the 33 SDK trees.
"""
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


def slot(o) -> int:
    return o.__dict__["_nslot"]


def read(o, key):
    return _h.combat_dump(slot(o))[key]


def ids(o, key):
    return read(o, key)


def _ship():
    from engine.appc.ships import ShipClass
    return ShipClass()


# ── the child lists (R7) ─────────────────────────────────────────────────────

def test_priority_add_ai_pushes_sorted_handles_and_keeps_list_identity():
    p = PriorityListAI()
    a, b = PlainAI(), PlainAI()
    lst = p._ais
    p.AddAI(a, 2)
    p.AddAI(b, 1)
    assert ids(p, "ain_ais") == [slot(b), slot(a)]
    assert ids(p, "ain_ais_priority") == [1, 2]
    assert read(p, "ain_ais_shape_ok") == 1
    assert read(p, "ain_ais_list_id") == id(lst) and p._ais is lst


def test_priority_remove_ai_rebinds_and_pushes_a_new_list_id():
    p = PriorityListAI()
    a, b = PlainAI(), PlainAI()
    lst = p._ais
    p.AddAI(a, 2)
    p.AddAI(b, 1)
    p.RemoveAI(a)
    assert ids(p, "ain_ais") == [slot(b)]
    assert ids(p, "ain_ais_priority") == [1]
    assert read(p, "ain_ais_list_id") == id(p._ais) != id(lst)


def test_priority_remove_by_priority_rebinds_and_pushes():
    p = PriorityListAI()
    a, b = PlainAI(), PlainAI()
    p.AddAI(a, 2)
    p.AddAI(b, 1)
    lst = p._ais
    p.RemoveAIByPriority(1)
    assert ids(p, "ain_ais") == [slot(a)]
    assert ids(p, "ain_ais_priority") == [2]
    assert read(p, "ain_ais_list_id") == id(p._ais) != id(lst)


def test_sequence_add_remove_and_remove_by_index_push():
    s = SequenceAI()
    a, b = PlainAI(), PlainAI()
    lst = s._ais
    s.AddAI(a)
    s.AddAI(b)
    assert ids(s, "ain_ais") == [slot(a), slot(b)]
    s.RemoveAI(a)
    assert ids(s, "ain_ais") == [slot(b)]
    s.RemoveAIByIndex(0)
    assert ids(s, "ain_ais") == []
    # Every one of them edits in place: the list keeps its identity.
    assert s._ais is lst and read(s, "ain_ais_list_id") == id(lst)
    # A Sequence's entries carry no priorities.
    assert ids(s, "ain_ais_priority") == []
    assert read(s, "ain_ais_shape_ok") == 1


def test_random_add_ai_pushes():
    r = RandomAI()
    a = PlainAI()
    r.AddAI(a)
    assert ids(r, "ain_ais") == [slot(a)]
    assert read(r, "ain_ais_list_id") == id(r._ais)
    assert read(r, "ain_ais_shape_ok") == 1


def test_random_get_ais_is_a_copy():                    # Task 3 review i5
    """As PriorityListAI's: an edit of the returned list cannot reach the
    node's mirrored `_ais` behind its push."""
    r = RandomAI()
    a, b = PlainAI(), PlainAI()
    r.AddAI(a)
    got = r.GetAIs()
    assert got == [a] and got is not r._ais
    got.append(b)
    assert r._ais == [a] and ids(r, "ain_ais") == [slot(a)]


def test_a_malformed_priority_entry_clears_shape_ok():
    p = PriorityListAI()
    a = PlainAI()
    p._ais = [("x", a)]
    assert read(p, "ain_ais_shape_ok") == 0
    assert ids(p, "ain_ais") == [native_combat.REF_UNREPRESENTABLE]
    p._ais = [(1, a)]
    assert read(p, "ain_ais_shape_ok") == 1
    assert ids(p, "ain_ais") == [slot(a)]


@pytest.mark.parametrize("entry", [
    lambda a: (True, a),            # a bool priority is not an exact int
    lambda a: (2**70, a),           # nor one the int64 row cannot hold
    lambda a: (1, a, 0),            # a 3-tuple
    lambda a: [1, a],               # a list, not a tuple
    lambda a: (1, object()),        # a row-less entry
    lambda a: (1, None),
])
def test_every_malformed_priority_shape_clears_shape_ok(entry):
    p = PriorityListAI()
    a = PlainAI()
    p._ais = [(0, PlainAI()), entry(a)]
    assert read(p, "ain_ais_shape_ok") == 0
    assert len(ids(p, "ain_ais")) == 2


@pytest.mark.parametrize("entry", [None, object(), (1, "pair")])
def test_a_sequence_entry_that_is_not_a_node_clears_shape_ok(entry):
    s = SequenceAI()
    s._ais = [PlainAI(), entry]
    assert read(s, "ain_ais_shape_ok") == 0
    assert ids(s, "ain_ais")[1] == native_combat.REF_UNREPRESENTABLE


def test_a_child_list_that_is_not_a_list_clears_shape_ok():
    s = SequenceAI()
    a = PlainAI()
    t = (a,)
    s._ais = t
    assert read(s, "ain_ais_shape_ok") == 0
    assert read(s, "ain_ais_list_id") == id(t)


# ── conditions ───────────────────────────────────────────────────────────────

def test_add_condition_pushes_condition_handles():
    c = ConditionalAI()
    t, u = TGCondition(), TGCondition()
    c.AddCondition(t)
    assert ids(c, "ain_conditions") == [slot(t)]
    c.AddCondition(u)
    assert ids(c, "ain_conditions") == [slot(t), slot(u)]


@pytest.mark.parametrize("value,exact", [(1, 1), (True, 0), (2.0, 0),
                                         (2**70, 0)])
def test_condition_status_exact_flag(value, exact):                  # P14
    t = TGCondition()
    t._status = value
    assert read(t, "cond_status_exact") == exact
    if exact:
        assert read(t, "cond_status") == value


def test_set_status_pushes_the_condition_status():
    t = TGCondition()
    assert (read(t, "cond_status"), read(t, "cond_status_exact")) == (0, 1)
    t.SetStatus(1)
    assert (read(t, "cond_status"), read(t, "cond_status_exact")) == (1, 1)
    t.SetStatus(-3)
    assert (read(t, "cond_status"), read(t, "cond_status_exact")) == (-3, 1)


# ── single references ────────────────────────────────────────────────────────

def test_set_contained_and_current_child_push():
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
    r._current_child = a
    assert read(r, "ain_current_child") == slot(a)


def test_the_node_ship_pushes_its_object_handle():
    ship = _ship()
    n = PlainAI(ship)
    assert read(n, "ain_ship") == slot(ship)
    assert read(PlainAI(), "ain_ship") == -1
    n._ship = object()
    assert read(n, "ain_ship") == native_combat.REF_UNREPRESENTABLE


# ── scalar flags ─────────────────────────────────────────────────────────────

def test_the_scalar_flags_push():
    n = PlainAI()
    assert read(n, "ain_interruptable") == 1
    n.SetInterruptable(0)
    assert read(n, "ain_interruptable") == 0
    s = SequenceAI()
    assert read(s, "ain_skip_dormant") == 0
    s.SetSkipDormant(1)
    assert read(s, "ain_skip_dormant") == 1
    s._skip_dormant = 7
    assert read(s, "ain_skip_dormant") == 7
    b = BuilderAI()
    assert (read(b, "ain_activated"), read(b, "ain_activation_failed")) == \
        (0, 0)
    b._activated = True
    b._activation_failed = True
    assert (read(b, "ain_activated"), read(b, "ain_activation_failed")) == \
        (1, 1)


def test_a_raising_flag_truth_raises_at_the_write_and_stores_nothing():
    class Bad:
        def __bool__(self):
            raise ZeroDivisionError("bad truth")
    n = PlainAI()
    with pytest.raises(ZeroDivisionError):
        n._interruptable = Bad()
    assert n.__dict__["_interruptable"] is True
    assert read(n, "ain_interruptable") == 1


# ── the preprocessor and the EvalFunc ────────────────────────────────────────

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
    pre._preprocessing_instance = inst
    assert read(pre, "ain_pre_inst_damage_event") == 0


def test_preprocessing_method_records_truth_and_a_stable_id():
    pre, q = PreprocessingAI(), PreprocessingAI()
    pre._preprocessing_method = "Update"
    i1 = read(pre, "ain_pre_method_id")
    assert read(pre, "ain_pre_method_truth") == 1
    q._preprocessing_method = "Update"
    assert read(q, "ain_pre_method_id") == i1
    q._preprocessing_method = "Other"
    assert read(q, "ain_pre_method_id") != i1
    pre._preprocessing_method = ""
    assert read(pre, "ain_pre_method_truth") == 0


def test_a_method_that_is_not_a_str_has_no_id():
    pre = PreprocessingAI()
    pre._preprocessing_method = 5
    assert read(pre, "ain_pre_method_id") == -1
    assert read(pre, "ain_pre_method_truth") == 1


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
    assert pre.__dict__["_preprocessing_instance"] is None
    assert (read(pre, "ain_pre_inst_set"), read(pre, "ain_pre_inst_addr")) \
        == (0, 0)


# ── the ship's root (R11, P10) ───────────────────────────────────────────────

def test_set_ai_and_clear_ai_push_ai_root_and_has_ai():
    ship = _ship()
    a = PlainAI(ship)
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (-1, 0)
    ship.SetAI(a)
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (slot(a), 1)
    ship._ai = object()
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (-2, 1)
    ship.ClearAI()
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (-1, 0)


def test_both_ai_root_writes_go_through_the_mirror_write_hook(monkeypatch):
    """Task 3 review i2: AiRootField's two writes (ai_root, has_ai) are both
    mirror writes through `_call`, the one hook every field's write takes."""
    ship = _ship()
    a = PlainAI(ship)
    seen = []
    real = native_combat._call

    def call(obj, fn, *args):
        seen.append((obj, fn, args[1]))
        return real(obj, fn, *args)
    monkeypatch.setattr(native_combat, "_call", call)
    ship.SetAI(a)
    fid = native_combat._fid
    assert [(o, f) for o, f, _k in seen] == [
        (ship, _h.combat_set_ref), (ship, _h.combat_set_i)]
    assert [k for _o, _f, k in seen] == [fid("ai_root"), fid("has_ai")]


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
    assert read(p, "ain_ais_list_id") == id(p._ais)
    assert read(p, "ain_ship") == slot(ship)
    assert (read(ship, "ai_root"), read(ship, "has_ai")) == (slot(p), 1)


def test_the_walk_pushes_a_random_pick():
    r = RandomAI()
    a = PlainAI()
    r.AddAI(a)
    a._script_instance = _Plain()
    ai_driver.tick_ai(r, 0.0)
    assert r._current_child is a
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
    from engine.appc.time_slice import g_kAIManager
    from tests.helpers.motion_stage import step_motion
    from tests.unit.test_ai_sdk_scripts_differential import CASES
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
    native_combat.audit_failures().clear()
    for i in range(60):
        ai_driver.tick_all_ai((i + 1) / 60.0)
        for s in ships + [target]:
            step_motion(s, 1.0 / 60.0)
    native_combat.audit_mirror()
    assert native_combat.audit_failures() == []
    # The audit compared the mirrored node fields: a stale row is seen.
    root = ships[0].GetAI()
    _h.combat_set_ref(slot(ships[0]), native_combat._fid("ai_root"), -1)
    native_combat.audit_mirror()
    assert ("ShipClass", "_ai") in native_combat.audit_failures()
    native_combat.audit_failures().clear()
    assert root is ships[0].GetAI()
    _h.combat_set_i(slot(root), native_combat._fid("ain_interruptable"),
                    0 if root._interruptable else 1)
    native_combat.audit_mirror()
    assert (type(root).__name__, "_interruptable") in \
        native_combat.audit_failures()
    native_combat.audit_failures().clear()
    # ... and a stale slot of a field the row holds as several (the audit
    # compares every slot): a child list's identity, a preprocessor's id().
    nodes = [n for s in ships if s.GetAI() is not None
             for n in s.GetAI().GetAllAIsInTree()]
    lister = next(n for n in nodes if n.__dict__.get("_ais"))
    pre = next(n for n in nodes
               if n.__dict__.get("_preprocessing_instance") is not None)
    _h.combat_set_i(slot(lister), native_combat._fid("ain_ais_list_id"), 0)
    _h.combat_set_i(slot(pre), native_combat._fid("ain_pre_inst_addr"), 0)
    native_combat.audit_mirror()
    failures = native_combat.audit_failures()
    assert (type(lister).__name__, "_ais") in failures
    assert (type(pre).__name__, "_preprocessing_instance") in failures
    native_combat.audit_failures().clear()
