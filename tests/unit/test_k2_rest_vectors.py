"""K2's resting-contact vectors (native App layer Stage 9+10, Task 0, R11;
spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §8
and §9 R11).

``tests/fixtures/k2_rest_vectors.json.gz``: per case of
``tests/helpers/k2_rest_scenes.CASES`` (a Galaxy's lit banks resting on a
Vor'cha or a rock, built from objects, no mission), today's presentation outputs
(shield splash, hit-VFX spawn, body conversion on real headless hull
instances) and, per tick, the rests presented (inputs), their number and
the gone ones: side-independent observations only (controller ruling C1),
defined in ``k2_rest_scenes.observe``, which E1 retargets to its native
observer. Recorded by
``python -m tests.helpers.k2_rest_scenes --record``; a moved vector is
BLOCKED (diagnose, then Mark rules), never re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import k2_rest_scenes as scenes

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

assert _h is not None and hasattr(_h, "combat_k2_drain"), (
    "stale build: rebuild build/ (cmake --build build -j 6)")

FILE = cv.path("k2_rest_vectors.json.gz")
_RECORDED = {}


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_record_case(name, monkeypatch):
    _RECORDED[name] = scenes.run(monkeypatch, scenes.CASES[name])


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
def test_record_write():
    assert sorted(_RECORDED) == sorted(scenes.CASES)
    cv.write(FILE, {"format": scenes.FORMAT, "cases": dict(_RECORDED)})


def test_the_file_covers_every_rest_path():
    doc = cv.load(FILE)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    cases = doc["cases"]

    def rows(name, kind):
        return [r for r in cases[name] if r[0] == kind]
    # Side-independent only (ruling C1): no python/native split, no
    # hand-back rows.
    text = cv.read_text(FILE)
    assert "k2_present_python" not in text and '"drained"' not in text
    assert rows("shielded", "shield")
    vfx = rows("unshielded", "hit_vfx")
    assert vfx and all(r[5] == "Vorcha" and r[6] for r in vfx), "no anchor"
    assert any(r[9] > 0 for r in rows("sparks", "hit_vfx")), "no sparks"
    assert all(r[5] is None for r in rows("no_instance", "hit_vfx"))
    assert any(r[8] == 2 for r in rows("rock", "hit_vfx")), "no rock kind"
    for name in cases:
        rests = rows(name, "rests")
        assert rests and all(r[3] == len(r[2]) for r in rests), name


@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_case_replays(name, monkeypatch):
    if cv.recording(FILE):
        pytest.skip("recording run")
    stored = cv.load(FILE)["cases"][name]
    live = scenes.run(monkeypatch, scenes.CASES[name])
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])
