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
from tests.helpers import ai_fields
from tests.helpers import ship_members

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
    ai_fields.set(node, "_script_instance", _Leaf(node, **kw))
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
    first = awv.run_scene(_small_scene, 6)
    second = awv.run_scene(_small_scene, 6)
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
    rec = awv.recorder_for(awv.synthetic_scene(mp, [ship]))
    (row,) = rec.snapshot()["ships"].values()
    return row


def _node_state(row, node):
    return row["nodes"][awv.node_key(node)]


def test_the_truth_fields_read_as_bool(monkeypatch):
    ship = _ship("T")
    seq = ai.SequenceAI_Create(ship, "Seq")
    ai_fields.set(seq, "_interruptable", 1)
    ai_fields.set(seq, "_skip_dormant", 1)
    ship.SetAI(seq)
    ship_members.put(ship, _use_target_offset=1)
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
                "_stationary", "_alert_level")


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


def test_the_snapshot_reads_the_record_members_not_an_attribute(
        monkeypatch):
    """A record member has no Python attribute (C runtime phase 2 Task 17):
    the snapshot reads it through the native field read, so a class
    property of the same name standing beside it is not what it reads."""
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
    assert state["_ship"] == awv._norm(ship)
    assert state["_ais"] == awv._norm(())
    assert state["_interruptable"] is True


# ── a vector: record, load, check ────────────────────────────────────────────

def test_a_vector_round_trips_and_checks_its_own_run(tmp_path):
    vector = awv.record("group/case", _small_scene, 6, root=tmp_path)
    assert (tmp_path / "group" / "case.json.gz").is_file()
    assert awv.load("group/case", root=tmp_path) == vector
    rec = awv.check("group/case", _small_scene, 6, root=tmp_path)
    assert rec.entries["native"] == 6
    assert vector["entries"] == {"native": 6, "walked": True,
                                 "conditional": True}


def test_check_names_the_tick_and_the_first_difference(tmp_path):
    vector = awv.record("g/c", _small_scene, 6, root=tmp_path)
    awv.write("g/c", awv.perturb(vector, "node_status"), root=tmp_path)
    with pytest.raises(AssertionError) as err:
        awv.check("g/c", _small_scene, 6, root=tmp_path)
    assert "g/c" in str(err.value) and "tick 0" in str(err.value)
    assert "_status" in str(err.value), err.value


def test_a_missing_vector_fails_naming_the_case(tmp_path):
    with pytest.raises(AssertionError, match="no vector for case g/none"):
        awv.check("g/none", _small_scene, 2, root=tmp_path)


def test_a_value_vector_round_trips(tmp_path):
    awv.write("g/v", awv.value_vector((3, [1, (2, None)])), root=tmp_path)
    awv.check_value("g/v", (3, [1, (2, None)]), root=tmp_path)
    with pytest.raises(AssertionError, match="g/v"):
        awv.check_value("g/v", (3, [1, (2, 0)]), root=tmp_path)


@pytest.mark.parametrize("nodeid,case", [
    ("tests/unit/test_ai_walk_vectors.py::test_x[2-0] (call)",
     "test_ai_walk_vectors/test_x[2-0]"),
    ("tests/unit/test_ai_sdk_scripts_vectors.py::"
     "test_sdk_script_walks_identically[compound/FedAttack] (call)",
     "test_ai_sdk_scripts_vectors/"
     "test_sdk_script_walks_identically[compound%2FFedAttack]"),
    ("tests/unit/test_ai_walk_vectors_launch.py::test_k1_gameloop_ai_trees "
     "(call)", "test_ai_walk_vectors_launch/test_k1_gameloop_ai_trees"),
    ("tests/unit/test_ai_walk_vectors_launch.py::test_sdk_dumb_fire_trees "
     "(call)", "test_ai_walk_vectors_launch/test_sdk_dumb_fire_trees"),
    ("tests/unit/test_stage5a_preprocessor_kinds.py::"
     "test_both_kinds_walk_identically[plain] (call)",
     "test_stage5a_preprocessor_kinds/test_both_kinds_walk_identically[plain]"),
    ("tests/unit/test_ai_node_memos.py::"
     "test_both_walkers_keep_the_same_entries (call)",
     "test_ai_node_memos/test_both_walkers_keep_the_same_entries"),
])
def test_a_case_is_named_by_its_module_and_test(nodeid, case):
    """The group is the test module's stem: the modules that hold the
    cases since Stage 7c Task 4 carry the group names the vectors were
    recorded under."""
    assert awv.case_base(nodeid) == case


# ── the vectors catch what the oracle caught (spec §10.3 step 4a) ───────────
#
# `check` is a native run, then `verify` against the vector. The replay
# tests (tests/unit/test_ai_walk_vectors.py and its siblings) prove each
# case's native run equals its vector, so here the vector itself stands in
# for the run: a perturbed vector must fail `verify` against it, exactly as
# `check` would fail on it.

_VECTORS = []


@pytest.fixture(autouse=True, scope="module")
def _drop_the_loaded_vectors():
    """The loaded vectors (~120 MB of JSON as Python objects) are dropped
    when this module ends: held for the session, every later test's
    ``gc.collect`` walks them."""
    yield
    _VECTORS.clear()


def _all_vectors():
    """Every recorded vector, loaded once for this module."""
    if not _VECTORS:
        _VECTORS.append(awv.all_vectors())
    return _VECTORS[0]


def _walk_vectors():
    return [(c, v) for c, v in _all_vectors() if "ticks" in v]


def _as_run(vector):
    """The run `check` makes, which equals the vector."""
    return vector["ticks"], dict(awv.entries_for(vector))


@pytest.mark.parametrize("how", awv.PERTURBATIONS)
def test_every_recorded_vector_fails_when_perturbed(how):
    vectors = _walk_vectors()
    assert vectors, "no recorded vectors (tools/record_ai_walk_vectors.py)"
    missed, not_applicable = [], []
    for case, vector in vectors:
        try:
            bad = awv.perturb(vector, how)
        except awv.NotApplicable:
            not_applicable.append(case)
            continue
        ticks, entries = _as_run(vector)
        if awv.verify(bad, ticks, entries) is None:
            missed.append(case)
    assert not missed, "%s not caught: %s" % (how, missed)
    # A perturbation with no place in a vector is allowed only for the one
    # checked reason: a tree that ends on its first tick (the roster clears
    # it) leaves no node in any snapshot, so it has no node status; its
    # statuses are in the call log, which the other perturbations cover.
    unexplained = [c for c in not_applicable
                   if not (how == "node_status" and _no_node_ever(c))]
    assert not unexplained, "%s has no place in: %s" % (how, unexplained)


def _no_node_ever(case):
    vector = dict(_all_vectors())[case]
    return not any(row["nodes"] for _log, snap in vector["ticks"]
                   for row in snap["ships"].values())


def test_every_recorded_value_vector_fails_when_perturbed(tmp_path):
    values = [(c, v) for c, v in _all_vectors() if "value" in v]
    assert values, "no recorded value vectors"
    for case, vector in values:
        awv.write("g/v", awv.perturb_value(vector), root=tmp_path)
        with pytest.raises(AssertionError, match="g/v"):
            awv.check_value("g/v", vector["value"], root=tmp_path)


def test_the_perturbations_are_six():
    assert awv.PERTURBATIONS == ("drop_call", "swap_calls", "node_status",
                                 "float_ulp", "drop_tick", "walk_due")


def _one_vector(tmp_path):
    return awv.record("g/c", _small_scene, 6, root=tmp_path)


# The former test_harness_catches_* intents (test_ai_walk_differential.py).

def test_catches_a_node_status_mutated(tmp_path):
    vector = _one_vector(tmp_path)
    ticks, entries = _as_run(vector)
    msg = awv.verify(awv.perturb(vector, "node_status"), ticks, entries)
    assert msg is not None and "_status" in msg, msg


def test_catches_an_extra_call(tmp_path):
    vector = _one_vector(tmp_path)
    ticks, entries = _as_run(vector)
    msg = awv.verify(awv.perturb(vector, "drop_call"), ticks, entries)
    assert msg is not None and "call log" in msg, msg


def test_catches_a_wrong_sleep_stamp(tmp_path):
    vector = _one_vector(tmp_path)
    ticks, entries = _as_run(vector)
    msg = awv.verify(awv.perturb(vector, "walk_due"), ticks, entries)
    assert msg is not None and "walk_due" in msg, msg


def test_catches_a_run_that_never_enters_the_native_walker(tmp_path):
    vector = _one_vector(tmp_path)
    ticks, entries = _as_run(vector)
    entries.update(native=0, native_roster=0)
    msg = awv.verify(vector, ticks, entries)
    assert msg is not None and "never entered the native walker" in msg


def test_catches_an_entry_that_never_starts_the_native_roster(tmp_path):
    vector = _one_vector(tmp_path)
    ticks, entries = _as_run(vector)
    entries["native_roster"] -= 1
    msg = awv.verify(vector, ticks, entries)
    assert msg is not None and "native roster never ran" in msg, msg


def test_catches_a_run_that_never_ran_the_native_walk_or_conditions(
        tmp_path):
    vector = _one_vector(tmp_path)
    ticks, entries = _as_run(vector)
    msg = awv.verify(vector, ticks, dict(entries, native_walk=0))
    assert msg is not None and "never ran the native walk" in msg, msg
    msg = awv.verify(vector, ticks, dict(entries, native_s2=0))
    assert msg is not None and "native condition evaluation" in msg, msg


# ── review fixes (m1, m3, m5, nits) ──────────────────────────────────────────

class _Unnamed:
    """An object with no GetName: recorded by type and identity."""


def test_an_unnamed_object_carries_its_first_seen_identity():
    with awv.identities():
        a, b = _Unnamed(), _Unnamed()
        na, nb, na2 = awv._norm(a), awv._norm(b), awv._norm(a)
    assert na[:2] == nb[:2] == ("type", "_Unnamed")
    assert na == na2 and na != nb, (na, nb)
    with awv.identities():                    # a fresh side counts afresh
        assert awv._norm(b) == na


def test_a_kept_object_swapped_for_an_equal_one_is_seen(monkeypatch):
    ship = _ship("K")
    pre = ai.PreprocessingAI_Create(ship, "Pre")
    ai_fields.set(pre, "_preprocessing_instance", _Unnamed())
    ship.SetAI(pre)
    rec = awv.recorder_for(awv.synthetic_scene(monkeypatch, [ship]))
    with awv.identities():
        first = rec.snapshot()
        ai_fields.set(pre, "_preprocessing_instance", _Unnamed())  # same type, new object
        second = rec.snapshot()
    key = awv.node_key(pre)
    assert (first["ships"] != second["ships"]), "identity swap unseen"
    one = first["ships"][repr(awv._norm(ship))]["nodes"][key]
    assert one["_preprocessing_instance"][:2] == ("type", "_Unnamed")


def test_the_int_fields_keep_their_raw_type(monkeypatch):
    ship = _ship("I")
    ship.SetAI(ai.PlainAI_Create(ship, "P"))
    # Owned since Stage 7c Task 2 (an OwnedScalar(int)): True is stored, and
    # read, as int(True), so the recorded engine writes (SetStationary's
    # int()) read as they always did.
    ship_members.put(ship, _stationary=True)
    fields = _snapshot_of(ship, monkeypatch)["fields"]
    assert fields["_stationary"] == ("int", 1) == awv._norm(1)
    assert fields["_alert_level"] == awv._norm(ship_members.get(ship, "_alert_level"))

    # The recorder keeps a read's raw type: a bool read still shows as a
    # bool (the record's raw read answering True, for this snapshot only;
    # the record itself stores an int).
    raw = ship_members.get
    with monkeypatch.context() as mp:
        mp.setattr(awv.ship_members, "get",
                   lambda obj, name, *d: True if (
                       obj is ship and name == "_stationary")
                   else raw(obj, name, *d))
        fields = _snapshot_of(ship, mp)["fields"]
    assert fields["_stationary"] is True              # not 1: a bool shows


def test_the_absent_sentinel_is_not_a_string():
    assert not isinstance(awv._ABSENT, str)
    assert awv._norm(awv._ABSENT) is awv._ABSENT
    assert awv._norm("<absent>") != awv._ABSENT


def test_a_recording_writes_only_for_a_passing_test(tmp_path):
    """The recording plugin: a test's vectors are written after its call
    passed, and dropped when it failed (its own assertions included)."""
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    probe = tmp_path / "test_probe_recording.py"
    probe.write_text(
        "from tests.helpers import ai_walk_vectors as awv\n"
        "def test_passes():\n"
        "    awv.recorded_value(1)\n"
        "def test_fails_after_recording():\n"
        "    awv.recorded_value(2)\n"
        "    assert False\n")
    out_dir = tmp_path / "out"
    env = dict(__import__("os").environ)
    env[awv.RECORD_ENV] = str(out_dir)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", str(probe), "-q",
         "-p", "no:cacheprovider", "-p", awv.RECORD_PLUGIN,
         "--rootdir", str(root), "-c", str(root / "pyproject.toml")],
        cwd=root, env=env, capture_output=True, text=True)
    assert "1 failed, 1 passed" in run.stdout, run.stdout + run.stderr
    written = sorted(p.name for p in out_dir.rglob("*.json.gz"))
    assert written == ["test_passes.json.gz"], written


def test_recording_without_the_plugin_refuses(monkeypatch, tmp_path):
    monkeypatch.setenv(awv.RECORD_ENV, str(tmp_path))
    monkeypatch.setattr(awv, "_PLUGIN", {"active": False})
    with pytest.raises(RuntimeError, match="record_ai_walk_vectors"):
        awv.recorded_value(1)


# ── digest vectors (Mark 2026-11-18: the two launch cases) ───────────────────
#
# The k1 game-loop fight and the SDK dumb-fire trees would be 8.2 MB and
# 4.4 MB as full vectors, so they are stored as one sha256 per tick of the
# same canonical record a full vector holds, plus the entry invariants.

def _sha256_hex(s):
    import hashlib
    return hashlib.sha256(s.encode()).hexdigest()


def test_only_the_launch_cases_are_digest_cases():
    assert awv.is_digest_case(
        "test_ai_walk_vectors_launch/test_k1_gameloop_ai_trees")
    assert awv.is_digest_case(
        "test_ai_walk_vectors_launch/test_sdk_dumb_fire_trees")
    assert not awv.is_digest_case("test_ai_walk_vectors/test_x")
    assert not awv.is_digest_case("test_ai_node_memos/test_y")


def test_a_digest_is_the_sha256_of_the_canonical_tick(tmp_path):
    """Of the canonical tick with its log FILTERED (the fixed R1 filter,
    Stage 9+10 controller ruling 2026-11-19: awv.filter_log)."""
    import json
    full = awv.record("g/full", _small_scene, 6, root=tmp_path, digest=False)
    dig = awv.record("g/dig", _small_scene, 6, root=tmp_path, digest=True)
    assert "ticks" not in dig and len(dig["digests"]) == 6
    assert dig["entries"] == full["entries"]
    for tick, digest in zip(full["ticks"], dig["digests"]):
        assert digest == _sha256_hex(
            json.dumps([awv.filter_log(tick[0]), tick[1]], sort_keys=True,
                       separators=(",", ":")))
    assert awv.digest_vector(full) == dig


def test_a_digest_vector_file_is_deterministic(tmp_path):
    """gzip with mtime 0 and no stored file name: a re-record of the same
    walk is byte-identical."""
    awv.record("g/a", _small_scene, 6, root=tmp_path, digest=True)
    first = awv.case_path("g/a", tmp_path).read_bytes()
    awv.record("g/a", _small_scene, 6, root=tmp_path, digest=True)
    assert awv.case_path("g/a", tmp_path).read_bytes() == first
    flags, mtime = first[3], first[4:8]
    assert mtime == b"\0\0\0\0"
    assert not flags & 0x08, "a file name is stored in the gzip header"


def test_a_digest_vector_checks_its_own_run(tmp_path):
    awv.record("g/d", _small_scene, 6, root=tmp_path, digest=True)
    rec = awv.check("g/d", _small_scene, 6, root=tmp_path)
    assert rec.entries["native"] == 6


def _mutated_small_scene(tick):
    """`_small_scene` with one planted change at `tick`: the "Plain" leaf
    is forced once (one extra ForceUpdate call, then a different schedule)."""
    def build(mp):
        scene = _small_scene(mp)
        (ship,) = scene.ships()
        plain = [n for n in _all_nodes(ship.GetAI())
                 if n.GetName() == "Plain"][0]
        inner = scene.step

        def step(i):
            if i == tick:
                plain.ForceUpdate()
            inner(i)
        scene.step = step
        return scene
    return build


def _all_nodes(root):
    out, todo = [], [root]
    while todo:
        n = todo.pop()
        out.append(n)
        todo.extend(awv._Recorder.children(n))
    return out


def test_digest_mode_catches_what_full_mode_catches(tmp_path):
    """One planted mutation, held to the full and the digest vector of the
    same walk: both fail, at the same tick."""
    awv.record("g/full", _small_scene, 8, root=tmp_path, digest=False)
    awv.record("g/dig", _small_scene, 8, root=tmp_path, digest=True)
    with pytest.raises(AssertionError) as full_err:
        awv.check("g/full", _mutated_small_scene(4), 8, root=tmp_path)
    with pytest.raises(AssertionError) as dig_err:
        awv.check("g/dig", _mutated_small_scene(4), 8, root=tmp_path)
    assert "tick 4" in str(full_err.value), full_err.value
    assert "tick 4" in str(dig_err.value), dig_err.value
    # The digest failure shows the run's tick in full: the planted call.
    assert "ForceUpdate" in str(dig_err.value), dig_err.value


@pytest.mark.parametrize("how", awv.PERTURBATIONS)
def test_a_digest_vector_fails_where_its_full_vector_fails(how, tmp_path):
    full = _one_vector(tmp_path)
    bad = awv.digest_vector(awv.perturb(full, how))
    ticks, entries = _as_run(full)
    assert awv.verify_digests(bad, awv.digest_vector(full)["digests"],
                              entries, ticks) is not None
    assert awv.verify_digests(awv.digest_vector(full),
                              awv.digest_vector(full)["digests"],
                              entries, ticks) is None


def test_a_digest_vector_holds_the_entry_invariants(tmp_path):
    full = _one_vector(tmp_path)
    dig = awv.digest_vector(full)
    ticks, entries = _as_run(full)
    entries.update(native=0, native_roster=0)
    msg = awv.verify_digests(dig, dig["digests"], entries, ticks)
    assert msg is not None and "never entered the native walker" in msg
