"""The VFX table and render feed vectors (native App layer Stage 9+10, Task
0, R10; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§7.2 D2 / D3 and §9 R10).

``tests/fixtures/presentation_feed_vectors.json.gz``: per case of
``tests/helpers/presentation_feed_scenes.CASES``, today's VFX tables (hit
VFX, shockwaves, warp-in flashes, explosion lights, camera shake, particle
controllers) and the five render feeds host_loop builds, tick by tick, with
P scripted and particle seeds masked. D2 / D3's native tables and feeds must
replay it. Recorded by ``python -m tests.helpers.presentation_feed_scenes
--record``; a moved vector is BLOCKED (diagnose, then Mark rules), never
re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import presentation_feed_scenes as scenes

FILE = cv.path("presentation_feed_vectors.json.gz")
_RECORDED = {}


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_record_case(name, monkeypatch):
    _RECORDED[name] = scenes.run(monkeypatch, scenes.CASES[name])


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
def test_record_write():
    assert sorted(_RECORDED) == sorted(scenes.CASES)
    cv.write(FILE, {"format": scenes.FORMAT, "cases": dict(_RECORDED)})


def test_the_file_covers_every_table_and_feed():
    doc = cv.load(FILE)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    tables = [r[2] for t in doc["cases"].values() for r in t
              if r[0] == "tables"]
    feeds = [r[2] for t in doc["cases"].values() for r in t
             if r[0] == "feeds"]
    # Every table and every feed is non-empty somewhere.
    for k in range(7):
        assert any(t[k] for t in tables), "table %d never filled" % k
    for k in (0, 1, 3, 4, 5):
        assert any(f[k] for f in feeds), "feed %d never filled" % k
    # Something was dropped for another frame: a table entry with no feed.
    assert any(len(t[0]) > len(f[3]) for t, f in zip(tables, feeds))
    # Frames (review I4): hit VFX in the viewed set, a mapped set at another
    # anchor (shifted in), an unmapped one and none (dropped).
    sets = {e[9] for t in tables for e in t[0]}
    assert {"V", "W", "X", None} <= sets, sets
    # No particle seed reached the file.
    assert '"seed"' not in cv.read_text(FILE)


@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_case_replays(name, monkeypatch):
    if cv.recording(FILE):
        pytest.skip("recording run")
    stored = cv.load(FILE)["cases"][name]
    live = scenes.run(monkeypatch, scenes.CASES[name])
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])
