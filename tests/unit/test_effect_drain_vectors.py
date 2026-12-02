"""The effect drain vectors (native App layer Stage 9+10, Task 0, R8; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2 D4
and §9 R8).

``tests/fixtures/effect_drain_vectors.json.gz``: per case of
``tests/helpers/effect_drain_diff.CASES``, today's drain with stub
deliveries: the delivery order (nesting, holds, the epoch), the gone rule,
errors strict and not, and the counts / queue size / deferring after each
op. D4's native drain must replay it exactly. RECORDED FROM the deleted
Python drain (Task D4) at Task 0; that Python is gone, so the file cannot be
re-recorded (its recorder and drift tests were removed at Task D6, as Stage
8's end did) and must never be hand-edited. A moved vector is BLOCKED
(diagnose, then Mark rules).
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import effect_drain_diff as diff
from tests.helpers import vector_outcome

FILE = cv.path("effect_drain_vectors.json.gz")


def test_the_file_covers_every_case_and_rule():
    doc = cv.load(FILE)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == diff.FORMAT
    assert sorted(doc["cases"]) == sorted(diff.CASES)
    rows = [r for t in doc["cases"].values() for r in t]
    delivered = {r[2] for r in rows if r[0] == "deliver"}
    assert set(diff.KINDS) | {"HIT_PRESENT"} <= delivered, sorted(
        set(diff.KINDS) - delivered)
    raised = {r[1] for r in rows if r[0] == "raised"}
    assert {"DrainRaise", "DrainAbort"} <= raised, raised
    assert any(r[0] == "logged" for r in rows)
    assert any(r[0] == "raised" and r[3] for r in rows), "no noted error"
    counts = [r[1] for r in rows if r[0] == "state"]
    assert any(c["skipped_gone"] for c in counts)
    probes = [r for r in rows if r[0] == "probe"]
    assert {True, False} <= {r[3] for r in probes}, probes
    assert any(r[0] == "freed" and r[2] for r in rows), "nothing freed"


@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_case_replays(name, monkeypatch):
    stored = cv.load(FILE)["cases"][name]
    live = diff.run(monkeypatch, diff.CASES[name])
    # The engine's notes on a raise compare by their door; the harness's
    # planted raise exactly (tests/helpers/vector_outcome.py).
    where = cv.first_difference(vector_outcome.comparable_doc(stored),
                                vector_outcome.comparable_doc(live))
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])
