"""Recorded tick-queue vectors (native App layer Stage 8d, Task 3).

``tests/fixtures/tick_queue_vectors.json`` is the ORACLE's trace
(tests/helpers/tick_queue_oracle.py, frozen) over seeded op streams, so the
native queues stay pinned once the oracle is retired (spec §4, at 8.end).
Re-record, from the project root, with::

    DAUNTLESS_TICK_QUEUE_RECORD=1 uv run pytest \\
        tests/unit/test_tick_queue_vectors.py -p no:cacheprovider

Two tests: the live engine replays every vector to the same trace; and the
file is byte-identical to a fresh recording from the oracle (a drift test, so
it goes with the oracle at 8.end). Seeds are chosen by coverage
(``diff.vector_seeds``); no path, time or address is stored.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests.helpers import tick_queue_diff as diff
from tests.unit.test_tick_queue_differential import _REQUIRED

_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "tick_queue_vectors.json"


@pytest.fixture
def impls(monkeypatch):
    live = diff.LiveImpl(monkeypatch)
    orc = diff.OracleImpl(live.et_group_changed, live.cond_types)
    yield live, orc
    live.clear_all()
    orc.clear_all()


def _load():
    return json.loads(_FILE.read_text())


def test_the_file_is_what_the_oracle_records(impls):
    _, orc = impls
    fresh = diff.dump_vectors(diff.record_vectors(orc, _REQUIRED))
    if os.environ.get("DAUNTLESS_TICK_QUEUE_RECORD") == "1":
        _FILE.write_text(fresh)
    assert _FILE.read_text() == fresh, (
        "tick_queue_vectors.json drifted from the oracle; re-record "
        "(module docstring)")
    # Deterministic: a second recording is byte-identical.
    assert diff.dump_vectors(diff.record_vectors(orc, _REQUIRED)) == fresh


def test_the_file_is_clean_and_covers_the_rules(impls):
    text = _FILE.read_text()
    assert "/Users/" not in text and "0x" not in text
    doc = json.loads(text)
    assert doc["format"] == diff.VECTORS_FORMAT and doc["vectors"]
    _, orc = impls
    seen = set()
    for vec in doc["vectors"]:
        ops = [diff._tuplify(o) for o in vec["ops"]]
        seen |= diff.coverage(ops, [diff._tuplify(r) for r in vec["trace"]])
    assert _REQUIRED <= seen, sorted(_REQUIRED - seen)


def test_live_engine_replays_every_vector(impls):
    live, _ = impls
    for vec in _load()["vectors"]:
        expected, actual = diff.replay_vector(vec, live)
        where = diff.first_difference(expected, actual)
        assert where is None, "seed %d: %s" % (vec["seed"], where)
