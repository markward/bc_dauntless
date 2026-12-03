"""The death and lifetime schedule vectors (native App layer Stage 9+10,
Task 0, R6; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§6 and §9 R6).

``tests/fixtures/death_schedule_vectors.json.gz``: per case of
``tests/helpers/death_schedule_diff.CASES``, the trace of today's Python
(every callback in order with the S1 / S2 digests after it, P draws as
events, the tables after every tick). Track C's native walks must replay
it exactly. RECORDED FROM the deleted Python walks (Track C) at Task 0;
that Python is gone (its recorder went at CLEANUP-C). C runtime phase 2
Task 4 rebuilt a recorder over today's native walks (``python -m
tests.helpers.death_schedule_diff --record``) for its ONE consented
re-record (Mark, spec 2026-11-21-c-runtime-phase2 §10): the game RNG became
one C stream, digested by ``_h.rng_state()``. Ruling OVR-1 (AUD-4, Mark
2026-11-22, consented re-record #7) re-recorded the ``ai_teardown`` case
alone (``DAUNTLESS_CONTRACT_RECORD=death_schedule_vectors.json.gz`` on its
replay test): SetAI / ClearAI call the in-system warp's C end directly, so
the recorder's module-attribute spy no longer logs their three no-flight
``end_warp`` calls; every other case is byte-identical. Never hand-edited;
any other move is BLOCKED (diagnose, then Mark rules).
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import death_schedule_diff as diff
from tests.helpers import vector_outcome as vo

FILE = cv.path("death_schedule_vectors.json.gz")

#: Every callback kind the vectors must contain (completeness).
REQUIRED = {"add_damage", "explosion", "light", "sound", "final", "SetDead",
            "end_warp", "SetTarget", "event", "splash", "DestroySystem",
            "release", "breakup", "swallowed", "hook", "del", "react",
            "SetTargetSubsystem"}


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
    live = diff.run(monkeypatch, diff.CASES[name])
    if cv.recording(FILE):
        cv.record_case(FILE, name, live, diff.FORMAT)
        return
    stored = _doc()["cases"][name]
    # A swallow's site label by its tag (tests/helpers/vector_outcome.py,
    # slice 5W); everything else exactly.
    where = cv.first_difference(vo.comparable_doc(stored),
                                vo.comparable_doc(live))
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])


def _end_warps(trace):
    return [r[2:4] for r in trace
            if isinstance(r[0], int) and r[1] == "end_warp"]


def test_the_recorder_names_a_native_flight_ends_own_reason(monkeypatch):
    """A flight native code ends is logged with the reason the flight
    ended for (15f-F8): CompleteStop's is "stopped", the death walk's
    "aborted". No case in the file has a native end that is not an abort,
    so no vector moves."""
    stopped = diff.run(monkeypatch, [
        ("ship", "S0"), ("transit", "S0", "dash"), ("stop", "S0")])
    assert _end_warps(stopped) == [["S0", "stopped"]]
    died = diff.run(monkeypatch, [
        ("ship", "S0"), ("transit", "S0", "dash"), ("lifetime", "S0", 0.3)]
        + [("tick", diff.DT)] * 4)
    assert _end_warps(died) == [["S0", "aborted"]]
