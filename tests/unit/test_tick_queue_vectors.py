"""Recorded tick-queue vectors (native App layer Stage 8d, Task 3).

``tests/fixtures/tick_queue_vectors.json`` is the retired ORACLE's trace (the
frozen Python tick queues, deleted at Stage 8.end) over seeded op streams,
seeds chosen by coverage, so the native queues stay pinned now the oracle is
gone (spec §4). It cannot be re-recorded; never hand-edit it. No path, time
or address is stored.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.helpers import tick_queue_diff as diff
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


def test_live_engine_replays_every_vector(live):
    for vec in _load()["vectors"]:
        expected, actual = diff.replay_vector(vec, live)
        where = diff.first_difference(expected, actual)
        assert where is None, "seed %d: %s" % (vec["seed"], where)
