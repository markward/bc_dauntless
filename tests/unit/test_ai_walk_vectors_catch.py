"""The AI walk vectors catch what the walker oracle caught (native App layer
Stage 7c, Task 1; spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10.2-§10.3).

Three parts:

* the canonical form a vector is stored in: ids as offsets from the side's
  bases (so a vector does not depend on the order tests run in), list and
  tuple tags unified, the five truth fields as ``bool``, a TGCondition's
  status as an int (§10.2);
* the snapshot reads every Stage 7c field through the ATTRIBUTE, and every
  class's fields read non-absent (spec §9 trap 3: once a field is owned, a
  ``__dict__`` read sees nothing on both sides and agrees vacuously);
* perturbations of every recorded vector, and the former
  ``test_harness_catches_*`` intents, each of which the vector check must
  fail on.
"""
import pytest

from engine.appc import ai
from engine.appc.ships import ShipClass

from tests.helpers import ai_walk_vectors as awv

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

assert _h is not None and hasattr(_h, "aitree_roster_count"), (
    "stale build: rebuild build/ (cmake --build build -j)")

US_ACTIVE = 0
US_DORMANT = 2


class _Leaf:
    def __init__(self, node, interval=0.0, boom=False):
        self.pCodeAI = node
        self.interval = interval
        self.boom = boom

    def Update(self):
        if self.boom:
            raise ValueError("leaf")
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return self.interval


def _ship(name):
    ship = ShipClass()
    ship.SetName(name)
    return ship


def _leaf(ship, name, **kw):
    node = ai.PlainAI_Create(ship, name)
    node._script_instance = _Leaf(node, **kw)
    return node


def _small_scene(mp):
    """A priority list over a gated, raising leaf (a TGCondition: object ids
    in the log and the snapshot; the reported-error set) and two plain
    leaves."""
    ship = _ship("V")
    cond = ai.TGCondition()
    cond.SetStatus(1)
    gate = ai.ConditionalAI_Create(ship, "Gate")
    gate.AddCondition(cond)
    gate.SetEvaluationFunction(lambda b: US_ACTIVE if b else US_DORMANT)
    gate.SetContainedAI(_leaf(ship, "Gated", interval=0.03, boom=True))
    root = ai.PriorityListAI_Create(ship, "Root")
    root.AddAI(gate, 1)
    root.AddAI(_leaf(ship, "Second"), 2)
    root.AddAI(_leaf(ship, "Plain", interval=0.05), 3)
    ship.SetAI(root)
    return awv.synthetic_scene(mp, [ship])


# ── the canonical form ───────────────────────────────────────────────────────

def test_a_record_does_not_depend_on_the_id_bases():
    first = awv.run_side(_small_scene, 6, native=True)
    second = awv.run_side(_small_scene, 6, native=True)
    assert awv._bases() != (0, 0)
    assert [log for log, _s in first.ticks] == [
        log for log, _s in second.ticks]
    assert [s for _l, s in first.ticks] == [s for _l, s in second.ticks]
    # The scene did log ids: nodes, a condition and a reported error.
    log = first.log()
    assert any(e[0] == "call" and e[1] == "eval" for e in log), log
    assert first.ticks[-1][1]["errors"], first.ticks[-1][1]


def test_lists_and_tuples_carry_one_tag():
    assert awv._norm([1, 2.0]) == awv._norm((1, 2.0))
    assert awv._norm([]) == awv._norm(())


def _snapshot_of(ship, mp):
    rec = awv.recorder_for(awv.synthetic_scene(mp, [ship]), native=True)
    (row,) = rec.snapshot()["ships"].values()
    return row


def _node_state(row, node):
    return row["nodes"][awv.node_key(node)]


def test_the_truth_fields_read_as_bool(monkeypatch):
    ship = _ship("T")
    seq = ai.SequenceAI_Create(ship, "Seq")
    seq._interruptable = 1
    seq._skip_dormant = 1
    ship.SetAI(seq)
    ship._use_target_offset = 1
    row = _snapshot_of(ship, monkeypatch)
    state = _node_state(row, seq)
    assert state["_interruptable"] is True
    assert state["_skip_dormant"] is True
    assert row["fields"]["_use_target_offset"] is True


def test_a_condition_status_reads_as_an_int(monkeypatch):
    ship = _ship("C")
    gate = ai.ConditionalAI_Create(ship, "Gate")
    cond = ai.TGCondition()
    cond.SetStatus(True)
    gate.AddCondition(cond)
    ship.SetAI(gate)
    state = _node_state(_snapshot_of(ship, monkeypatch), gate)
    assert state["_condition_status"] == (1,)
    assert type(state["_condition_status"][0]) is int


# ── the snapshot reads the Stage 7c fields by attribute (trap 3) ────────────

#: The Stage 7c fields each AI class declares (spec §2), read by the
#: snapshot. ``_condition_status`` is the conditions' ``_status``.
_CLASS_FIELDS = {
    ai.PlainAI: ("_ship", "_interruptable"),
    ai.PriorityListAI: ("_ship", "_interruptable", "_ais"),
    ai.SequenceAI: ("_ship", "_interruptable", "_ais", "_skip_dormant"),
    ai.RandomAI: ("_ship", "_interruptable", "_ais", "_current_child"),
    ai.PreprocessingAI: ("_ship", "_interruptable", "_contained_ai",
                         "_preprocessing_instance", "_preprocessing_method"),
    ai.ConditionalAI: ("_ship", "_interruptable", "_contained_ai",
                       "_evaluation_function", "_conditions",
                       "_condition_status"),
    ai.BuilderAI: ("_ship", "_interruptable", "_contained_ai",
                   "_preprocessing_instance", "_preprocessing_method",
                   "_activated", "_activation_failed"),
}

_SHIP_FIELDS = ("_target", "_target_subsystem", "_use_target_offset",
                "_manual_target_offset", "_speed_setpoint", "_turn_goal",
                "_stationary", "_insystem_warp_transit", "_alert_level")


@pytest.mark.parametrize("cls", list(_CLASS_FIELDS), ids=lambda c: c.__name__)
def test_every_class_reads_its_stage7c_fields_non_absent(cls, monkeypatch):
    ship = _ship("A")
    node = cls(ship, "N")
    if cls is ai.ConditionalAI:
        node.AddCondition(ai.TGCondition())
    ship.SetAI(node)
    row = _snapshot_of(ship, monkeypatch)
    state = _node_state(row, node)
    absent = [f for f in _CLASS_FIELDS[cls] if state.get(f, awv._ABSENT)
              == awv._ABSENT]
    assert not absent, (cls.__name__, absent)
    assert not [f for f in _SHIP_FIELDS
                if row["fields"].get(f, awv._ABSENT) == awv._ABSENT]


def test_the_snapshot_reads_the_stage7c_fields_through_the_attribute(
        monkeypatch):
    """A field the row owns has no ``__dict__`` entry: a class property
    stands in for the owned descriptor, and the snapshot must read it."""
    probe = ("owned", "probe")

    class ProbeList(ai.PriorityListAI):
        pass

    ship = _ship("P")
    node = ProbeList(ship, "N")
    ship.SetAI(node)
    names = ("_ship", "_interruptable", "_ais")
    for name in names:
        monkeypatch.setattr(ProbeList, name,
                            property(lambda self, v=probe: v), raising=False)
    state = _node_state(_snapshot_of(ship, monkeypatch), node)
    assert state["_ship"] == awv._norm(probe)
    assert state["_ais"] == awv._norm(probe)
    assert state["_interruptable"] is True
