"""The damage-system queue vectors (native App layer Stage 9+10, Task 0,
R7; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§6.2 C3 and §9 R7).

``tests/fixtures/damage_queue_vectors.json.gz``: per case of
``tests/helpers/damage_queue_diff.CASES``, today's warp-core breach, visible
damage and internal blast queues: every renderer call (spied, with its
arguments), shockwave / hit-VFX spawn, ``after_wear`` callout, and the
tables after each tick. C3's native tables must replay it exactly.
RECORDED FROM the deleted Python queues (Task C3) at Task 0; that Python is
gone, so the file cannot be re-recorded (its recorder and recording-run
tests were removed at CLEANUP-C, as Task D6 did for R8-R11) and must never
be hand-edited. A moved vector is BLOCKED (diagnose, then Mark rules).
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import damage_queue_diff as diff
from tests.helpers import vector_outcome as vo

FILE = cv.path("damage_queue_vectors.json.gz")

REQUIRED = {"hull_damage_add", "damage_decal_add", "breach_burst",
            "ray_trace_mesh", "world_to_body", "shockwave", "hit_vfx",
            "after_wear", "swallowed", "react"}


def test_the_file_covers_every_case_and_call():
    doc = cv.load(FILE)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == diff.FORMAT
    assert sorted(doc["cases"]) == sorted(diff.CASES)
    names = {r[1] for t in doc["cases"].values() for r in t
             if r and isinstance(r[0], int)}
    assert REQUIRED <= names, sorted(REQUIRED - names)


@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_case_replays(name, monkeypatch):
    stored = cv.load(FILE)["cases"][name]
    live = diff.run(monkeypatch, diff.CASES[name])
    # A swallow's site label by its tag (tests/helpers/vector_outcome.py,
    # slice 5W); everything else exactly.
    where = cv.first_difference(vo.comparable_doc(stored),
                                vo.comparable_doc(live))
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])
