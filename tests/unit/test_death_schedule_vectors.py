"""The death and lifetime schedule vectors (native App layer Stage 9+10,
Task 0, R6; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§6 and §9 R6).

``tests/fixtures/death_schedule_vectors.json.gz``: per case of
``tests/helpers/death_schedule_diff.CASES``, the trace of today's Python
(every callback in order with the S1 / S2 digests after it, P draws as
events, the tables after every tick). Track C's native walks must replay
it exactly. Recorded by ``python -m tests.helpers.death_schedule_diff
--record``; a moved vector is BLOCKED (diagnose, then Mark rules), never
re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import death_schedule_diff as diff

FILE = cv.path("death_schedule_vectors.json.gz")
_RECORDED = {}

#: Every callback kind the vectors must contain (completeness).
REQUIRED = {"add_damage", "explosion", "light", "sound", "final", "SetDead",
            "end_warp", "SetTarget", "event", "splash", "DestroySystem",
            "release", "breakup", "swallowed", "hook", "del", "react",
            "SetTargetSubsystem"}


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_record_case(name, monkeypatch):
    _RECORDED[name] = diff.run(monkeypatch, diff.CASES[name])


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
def test_record_write():
    assert sorted(_RECORDED) == sorted(diff.CASES)
    cv.write(FILE, {"format": diff.FORMAT, "cases": dict(_RECORDED)})


def _doc():
    return cv.load(FILE)


def test_the_file_covers_every_case_and_callback():
    doc = _doc()
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == diff.FORMAT
    assert sorted(doc["cases"]) == sorted(diff.CASES)
    kinds = {r[1] for t in doc["cases"].values() for r in t
             if r and isinstance(r[0], int)}
    assert REQUIRED <= kinds, sorted(REQUIRED - kinds)
    raised = {r[1] for t in doc["cases"].values() for r in t
              if r[0] == "raised"}
    assert {"HarnessRaise", "HarnessAbort"} <= raised, raised
    events = {r[3] for t in doc["cases"].values() for r in t
              if isinstance(r[0], int) and r[1] == "event"}
    assert "ET_OBJECT_DESTROYED" in events and "ET_OBJECT_EXPLODING" in \
        events
    assert any(r[0] == "P" for t in doc["cases"].values() for r in t)


@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_case_replays(name, monkeypatch):
    if cv.recording(FILE):
        pytest.skip("recording run")
    stored = _doc()["cases"][name]
    live = diff.run(monkeypatch, diff.CASES[name])
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])
