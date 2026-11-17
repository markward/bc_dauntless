"""The AI node scheduling scalars live in their mirror rows (native App layer
Stage 5c Task 2; spec
docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
§1 row 1, R2, R9, R16, risk 1; plan rulings P9, P17; pre-flight rulings PF2,
PF8).

The eight scalars the walk writes are OWNED by the node's AiNode row: while
the row lives it is the only copy (nothing in ``__dict__``), a row write is
what Python reads, ``forget_rows`` hands the values back, a pickle carries
them, and the C getter ``HasFocus`` reads the row. ``_last_preprocess_status``
stores only an exact int 0-4 as given; any other value is stored as the
first ``PS_*`` it ``==``, else ``PS_INVALID``, and counted (P17). A subclass
that shadows an owned field raises at construction (PF2). The walk
differential's snapshot reads the fields through their descriptors, so a
row change is seen there (risk 1).
"""
import pickle

import pytest

import _dauntless_host as _h

from engine.appc import native_combat
from engine.appc.ai import (ArtificialIntelligence, PlainAI,
                            PreprocessingAI, SequenceAI)
from tests.helpers import ai_walk_diff as awd

fid = native_combat._fid


OWNED = [(PlainAI, "_status", 0), (PlainAI, "_has_focus", False),
         (PlainAI, "_got_focus_called", False),
         (PlainAI, "_next_update_time", 0.0),
         (PlainAI, "_is_active_in_tree", False),
         (PreprocessingAI, "_last_preprocess_status", 0),
         (SequenceAI, "_current_index", 0),
         (SequenceAI, "_loops_remaining", 1)]


@pytest.mark.parametrize("cls,attr,initial", OWNED)
def test_the_row_is_the_only_copy(cls, attr, initial):
    n = cls()
    got = getattr(n, attr)
    assert got == initial and type(got) is type(initial)
    assert attr not in n.__dict__


def test_a_row_write_is_what_python_reads():
    n = PlainAI()
    _h.combat_set_i(n.__dict__["_nslot"], fid("ain_status"), 2)
    assert n._status == 2 and n.IsActive() == 0


@pytest.mark.parametrize("value,stored", [
    (0, 0), (3, 3), (4, 4), (7, 4), (2**70, 4), (True, 1), (1.0, 1),
    (2.0, 2), ("x", 4), (None, 4)])
def test_last_preprocess_status_coerces(value, stored):          # P17, RF 5
    pre = PreprocessingAI()
    before = native_combat.ai_row_counts()["last_status_coerced"]
    pre._last_preprocess_status = value
    assert pre._last_preprocess_status == stored
    assert type(pre._last_preprocess_status) is int
    coerced = not (type(value) is int and 0 <= value <= 4)
    assert native_combat.ai_row_counts()["last_status_coerced"] - before \
        == int(coerced)


def test_the_ps_constants_are_the_nodes():
    assert native_combat.PreprocessStatusField._PS == (
        PreprocessingAI.PS_NORMAL, PreprocessingAI.PS_SKIP_ACTIVE,
        PreprocessingAI.PS_SKIP_DORMANT, PreprocessingAI.PS_DONE,
        PreprocessingAI.PS_INVALID)


def test_forget_rows_hands_owned_values_back():
    n = PlainAI()
    n._status = 2
    native_combat.forget_rows()
    _h.combat_clear()
    assert n.__dict__["_status"] == 2


def test_a_node_built_before_configure_moves_its_values_into_the_row():
    native_combat.reset()
    s = SequenceAI()
    s._current_index = 2
    assert s.__dict__["_current_index"] == 2      # no live mirror: the dict
    native_combat.configure({})
    assert s._current_index == 2 and s._loops_remaining == 1
    assert "_current_index" not in s.__dict__
    assert _h.combat_dump(s.__dict__["_nslot"])["ain_current_index"] == 2


def test_pickle_carries_owned_values():
    s = SequenceAI()
    s._current_index = 1
    s._loops_remaining = -1
    s2 = pickle.loads(pickle.dumps(s))
    assert (s2._current_index, s2._loops_remaining) == (1, -1)
    assert "_current_index" not in s2.__dict__


def test_has_focus_getter_reads_the_row():
    n = PlainAI()
    _h.combat_set_i(n.__dict__["_nslot"], fid("ain_has_focus"), 1)
    assert n.HasFocus() == 1
    # Read as is_dead reads `_dead` (owned_truth): the owned-field replica,
    # no Python attribute lookup.
    out, sites = _h._test_getter_fast_path(
        n, "ArtificialIntelligence.HasFocus")
    assert out == 1 and "owned_fast" in sites, sites


class _BadBool:
    def __bool__(self):
        raise ZeroDivisionError("bad truth")


def test_an_owned_field_rejects_what_its_row_cannot_hold():
    with pytest.raises(TypeError):
        PlainAI()._status = 2**70
    with pytest.raises(ZeroDivisionError):
        PlainAI()._has_focus = _BadBool()


def test_a_subclass_shadowing_an_owned_field_raises_at_construction():  # PF2
    class P(PlainAI):
        _status = property(lambda self: 0)
    with pytest.raises(TypeError, match="_status"):
        P()


def _ship(name):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName(name)
    return ship


def test_the_harness_snapshot_sees_a_row_change(monkeypatch):    # risk 1
    s = _ship("Snap")
    plain = PlainAI(s, "Plain")
    s.SetAI(plain)
    rec = awd.recorder_for(awd.synthetic_scene(monkeypatch, [s]), native=True)
    snap0 = rec.snapshot()
    _h.combat_set_i(plain.__dict__["_nslot"], fid("ain_status"), 2)
    assert rec.snapshot() != snap0


# ── the walk reads and writes them by handle (brief: aitree.cc) ─────────────

class _Script:
    def __init__(self, ai, status=0):
        self.pCodeAI = ai
        self.status = status
        self.updates = 0

    def Update(self):
        self.updates += 1
        return self.status

    def GetNextUpdateTime(self):
        return 0.5


class _Pre:
    def __init__(self, ai, result):
        self.pCodeAI = ai
        self.result = result

    def PreUpdate(self, dEndTime):
        return self.result

    def GetNextUpdateTime(self):
        return 0.25


def _owned_counts():
    return dict(zip(("row_reads", "row_writes", "generic_reads",
                     "generic_writes"), _h.aitree_owned_counts()))


def _stock_tree():
    from engine.appc.ai import PriorityListAI
    leaf = PlainAI(None, "Leaf")
    leaf._script_instance = _Script(leaf)
    seq = SequenceAI(None, "Seq")
    seq.SetLoopCount(-1)
    seq.AddAI(leaf)
    pre = PreprocessingAI(None, "Pre")
    pre.SetPreprocessingMethod(_Pre(pre, 0), "PreUpdate")
    pre.SetContainedAI(seq)
    root = PriorityListAI(None, "Root")
    root.AddAI(pre, 1)
    return root, pre, seq, leaf


def test_the_walk_reads_and_writes_the_owned_fields_by_handle():
    from engine.appc import ai_driver
    root, pre, seq, leaf = _stock_tree()
    before = _owned_counts()
    for t in range(4):
        ai_driver.tick_ai(root, t * 1.0)
    after = _owned_counts()
    delta = {k: after[k] - before[k] for k in after}
    assert delta["row_reads"] > 20 and delta["row_writes"] > 10, delta
    assert delta["generic_reads"] == 0 and delta["generic_writes"] == 0, delta
    # What the walk wrote is in the rows, and only there.
    assert leaf._script_instance.updates == 4
    assert leaf._has_focus is True and pre._has_focus is True
    assert leaf._next_update_time == 3.5 and pre._next_update_time == 3.25
    for n in (root, pre, seq, leaf):
        assert not {"_status", "_has_focus", "_got_focus_called",
                    "_next_update_time", "_is_active_in_tree"} \
            & set(n.__dict__), n


def test_a_value_the_row_cannot_hold_goes_through_the_descriptor():
    """A script's status the int64 row cannot hold reaches the descriptor,
    which raises its own TypeError (brief: `PyObject_SetAttr`)."""
    from engine.appc import ai_driver
    leaf = PlainAI(None, "Big")
    leaf._script_instance = _Script(leaf, status=2**70)
    with pytest.raises(TypeError, match="_status"):
        ai_driver.tick_ai(leaf, 0.0)
    assert leaf._status == 0 and "_status" not in leaf.__dict__


def test_a_coerced_preprocessor_result_is_counted_by_the_walk():
    from engine.appc import ai_driver
    pre = PreprocessingAI(None, "Seven")
    pre.SetPreprocessingMethod(_Pre(pre, 7), "PreUpdate")
    pre.SetContainedAI(PlainAI(None, "Inner"))
    before = native_combat.ai_row_counts()["last_status_coerced"]
    ai_driver.tick_ai(pre, 0.0)
    assert pre._last_preprocess_status == 4
    assert native_combat.ai_row_counts()["last_status_coerced"] - before == 1
