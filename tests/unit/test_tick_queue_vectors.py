"""Recorded tick-queue vectors (native App layer Stage 8d, Task 3).

``tests/fixtures/tick_queue_vectors.json`` was the retired ORACLE's trace (the
frozen Python tick queues, deleted at Stage 8.end) over seeded op streams,
seeds chosen by coverage, so the native queues stay pinned now the oracle is
gone (spec §4). No path, time or address is stored; never hand-edit it.

Re-recorded ONCE from the live engine under Ruling OVR-1 (C runtime phase 2,
consented re-record #5, Mark 2026-11-22): the alert drain applies a level
through ShipClass's C SetAlertLevel, never the harness ships' Python
override, so the trace's per-call ``alert`` rows and the reactions armed on
ships became ``alert_applied`` rows (tick_queue_diff's THE TRACE). The
recorder: this file's replay test run with ``DAUNTLESS_CONTRACT_RECORD=
tick_queue_vectors.json`` (tests/helpers/contract_vectors.py), the same
seeds and op streams (each checked against ``gen_ops``), traced live. Any
other move is BLOCKED (diagnose, then Mark rules).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import tick_queue_diff as diff
from tests.helpers import vector_outcome as vo
from tests.unit.test_tick_queue_differential import _REQUIRED

_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "tick_queue_vectors.json"


@pytest.fixture
def live(monkeypatch):
    impl = diff.LiveImpl(monkeypatch)
    yield impl
    impl.clear_all()


def _load():
    return json.loads(_FILE.read_text())


def test_the_file_is_clean_and_covers_the_rules():
    text = _FILE.read_text()
    assert "/Users/" not in text and "0x" not in text
    doc = json.loads(text)
    assert doc["format"] == diff.VECTORS_FORMAT and doc["vectors"]
    seen = set()
    for vec in doc["vectors"]:
        ops = [diff._tuplify(o) for o in vec["ops"]]
        seen |= diff.coverage(ops, [diff._tuplify(r) for r in vec["trace"]])
    assert _REQUIRED <= seen, sorted(_REQUIRED - seen)


def _record(live):
    """The consented re-record: the file's seeds, their op streams
    regenerated (and checked equal to the stored ones), traced live."""
    doc = _load()
    vectors = []
    for vec in doc["vectors"]:
        ops = diff.gen_ops(vec["seed"], doc["n_ops"])
        assert diff._listify(ops) == vec["ops"], vec["seed"]
        vectors.append({"ops": vec["ops"], "seed": vec["seed"],
                        "trace": diff._listify(diff.run(ops, live))})
    out = {"format": doc["format"], "n_ops": doc["n_ops"], "vectors": vectors}
    _FILE.write_text(json.dumps(out, separators=(",", ":")) + "\n")


def _replayed(vec, impl):
    """`vec`'s stored trace and today's, each with a ``cond_fail`` row's
    site label by its tag (tests/helpers/vector_outcome.py, slice 5W); its
    planted message and everything else exactly."""
    return tuple(vo.comparable_doc(t) for t in diff.replay_vector(vec, impl))


def test_live_engine_replays_every_vector(live):
    if cv.recording(_FILE):
        _record(live)
        return
    for vec in _load()["vectors"]:
        expected, actual = _replayed(vec, live)
        where = diff.first_difference(expected, actual)
        assert where is None, "seed %d: %s" % (vec["seed"], where)


def test_a_replay_does_not_depend_on_the_event_type_counter(monkeypatch):
    """The vectors hold the scene's condition event types as numbers (1200
    up: the counter where the per-test reset once put it). The counter is
    never reset now (checkpoint A sweep R1, Ruling CPA-20 (2)), so LiveImpl
    takes them from 1200 itself, whatever ran before in the process."""
    import App
    monkeypatch.setattr(App, "_next_event_type_id",
                        App._next_event_type_id + 4321)
    impl = diff.LiveImpl(monkeypatch)
    try:
        vec = _load()["vectors"][0]
        expected, actual = _replayed(vec, impl)
        assert diff.first_difference(expected, actual) is None
    finally:
        impl.clear_all()
