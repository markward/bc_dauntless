"""The damage-system queue vectors (native App layer Stage 9+10, Task 0,
R7; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§6.2 C3 and §9 R7).

``tests/fixtures/damage_queue_vectors.json.gz``: per case of
``tests/helpers/damage_queue_diff.CASES``, today's warp-core breach, visible
damage and internal blast queues: every renderer call (spied, with its
arguments), shockwave / hit-VFX spawn, ``after_wear`` callout, and the
tables after each tick. C3's native tables must replay it exactly. Recorded
by ``python -m tests.helpers.damage_queue_diff --record``; a moved vector
is BLOCKED (diagnose, then Mark rules), never re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import damage_queue_diff as diff

FILE = cv.path("damage_queue_vectors.json.gz")
_RECORDED = {}

REQUIRED = {"hull_damage_add", "damage_decal_add", "breach_burst",
            "ray_trace_mesh", "world_to_body", "shockwave", "hit_vfx",
            "after_wear", "swallowed", "react"}


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_record_case(name, monkeypatch):
    _RECORDED[name] = diff.run(monkeypatch, diff.CASES[name])


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
def test_record_write():
    assert sorted(_RECORDED) == sorted(diff.CASES)
    cv.write(FILE, {"format": diff.FORMAT, "cases": dict(_RECORDED)})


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
    if cv.recording(FILE):
        pytest.skip("recording run")
    stored = cv.load(FILE)["cases"][name]
    live = diff.run(monkeypatch, diff.CASES[name])
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])
