"""HIT_PRESENT's structure vectors (native App layer Stage 9+10, Task 0,
R9; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§7.2 D5 and §9 R9).

``tests/fixtures/hit_present_vectors.json.gz``: per case of
``tests/helpers/hit_present_corpus.CASES``, today's ``hit_feedback.dispatch``
with P SCRIPTED (``hit_present_corpus.ScriptedP``; no P value recorded):
every renderer call, hit-VFX spawn, callout and P event in order, and the
camera energy after each hit. D5's native HIT_PRESENT must replay it.
Recorded by ``python -m tests.helpers.hit_present_corpus --record``; a moved
vector is BLOCKED (diagnose, then Mark rules), never re-recorded (D1's
named P re-recording does not touch this file: P is scripted).
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import hit_present_corpus as corpus

FILE = cv.path("hit_present_vectors.json.gz")
_RECORDED = {}

REQUIRED = {"shield_hit", "hit_vfx", "world_to_body", "damage_decal_add",
            "hull_damage_add", "hull_damage_add_body", "play_audio",
            "emit_smoke", "after_wear", "record_hit", "swallowed", "P",
            "camera", "drain"}


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
@pytest.mark.parametrize("name", sorted(corpus.CASES))
def test_record_case(name, monkeypatch):
    _RECORDED[name] = corpus.run(monkeypatch, corpus.CASES[name])


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
def test_record_write():
    assert sorted(_RECORDED) == sorted(corpus.CASES)
    cv.write(FILE, {"format": corpus.FORMAT, "p_values":
                    list(corpus.P_VALUES), "cases": dict(_RECORDED)})


def test_the_file_covers_every_effect():
    doc = cv.load(FILE)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == corpus.FORMAT
    assert doc["p_values"] == list(corpus.P_VALUES)
    assert sorted(doc["cases"]) == sorted(corpus.CASES)
    rows = [r for t in doc["cases"].values() for r in t]
    names = {r[0] for r in rows}
    assert REQUIRED <= names, sorted(REQUIRED - names)
    # Every severity reaches the hull visual and the audio callout.
    assert {r[3] for r in rows if r[0] == "hit_vfx"} == {1, 2}
    assert {r[1] for r in rows if r[0] == "play_audio"} == {0, 1, 2}
    # The camera kicked (the player) and stayed still (anyone else).
    energies = {r[1] for r in rows if r[0] == "camera"}
    assert len(energies) > 2, energies


@pytest.mark.parametrize("name", sorted(corpus.CASES))
def test_case_replays(name, monkeypatch):
    if cv.recording(FILE):
        pytest.skip("recording run")
    stored = cv.load(FILE)["cases"][name]
    live = corpus.run(monkeypatch, corpus.CASES[name])
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])
