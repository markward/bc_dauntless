"""The subsystem match's vectors (native App layer Stage 11+12, Task 0, R9;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §8
E3 and §9 R9).

``tests/fixtures/subsystem_match_vectors.json.gz``: per case of
``tests/helpers/subsystem_match_scenes.CASES`` (every stock ship script,
built through ``loadspacehelper.CreateShip``, and sdk_ai_world's equipped
ship), each ship's subsystem tree, the ``StartGetSubsystemMatch`` /
``GetNextSubsystemMatch`` / ``EndGetSubsystemMatch`` walk for every CT tag
of the subsystem table plus ``None``, an unknown tag and ``True``, and
``GetCombinedConditionPercentage`` per subsystem at full condition and
after scripted damage. Track E's C match methods and C combined
percentage (E3) must replay it. Recorded by
``python -m tests.helpers.subsystem_match_scenes --record``; a moved
vector is BLOCKED after Task 0 (diagnose, then Mark rules), never
re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import subsystem_match_scenes as scenes

FILE = cv.path("subsystem_match_vectors.json.gz")
_RUNS = {}


def _run(name, monkeypatch):
    _RUNS[name] = cv.canon(scenes.run(monkeypatch, scenes.CASES[name]))
    return _RUNS[name]


def _doc(monkeypatch):
    """Today's whole document: every case (each run once per session,
    kept by the per-case test that ran it). A case not run yet runs here,
    after the conftest's per-test reset, so it starts as clean as in its
    own test."""
    for name in scenes.CASES:
        if name not in _RUNS:
            import tests.conftest as conftest
            conftest._reset_leakable_engine_globals()
            with monkeypatch.context() as mp:
                _run(name, mp)
    return {"format": scenes.FORMAT,
            "cases": {n: _RUNS[n] for n in scenes.CASES}}


def _covered(monkeypatch):
    """What the completeness test checks: the file, or in a recording run
    (DAUNTLESS_CONTRACT_RECORD names it) today's document, which that run
    writes (test_the_file_is_todays)."""
    if cv.recording(FILE):
        return cv.canon(_doc(monkeypatch))
    return cv.load(FILE)


def test_the_file_covers_every_match_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    text = cv.dumps(doc)
    assert '"<' not in text, "an object reached the file unlabelled"
    ships = [s for case in doc["cases"].values() for s in case]
    stock = [s["ship"] for s in ships if s["ship"] != "sdk_ai_world"]
    assert stock == scenes.stock_ship_names()
    assert len(stock) >= 40, stock
    for s in ships:
        assert sorted(s["match"]) == sorted(
            list(scenes.TAG_NAMES) + [n for n, _t in scenes.EXTRA])
        for name, _t in scenes.EXTRA:
            assert s["match"][name] == [[], None], (s["ship"], name)
        # CT_SHIP_SUBSYSTEM: every top-level slot (isinstance on the base),
        # never a child.
        tops = s["match"]["CT_SHIP_SUBSYSTEM"][0]
        assert tops and set(tops) <= {lab for lab, _c in s["tree"]}
    # Subclass matches: a weapon system tag matching phasers and torpedoes
    # together; children (banks, tubes) in the trees.
    weapons = [s for s in ships if len(s["match"]["CT_WEAPON_SYSTEM"][0]) >= 2]
    assert weapons
    assert any(len(s["tree"]) > len(s["match"]["CT_SHIP_SUBSYSTEM"][0])
               for s in ships)
    # The scripted damage moved the percentages.
    assert all(s["combined"]["full"] != s["combined"]["damaged"]
               for s in ships)
    one = (1.0).hex()
    assert any(p != one for s in ships for _l, p in s["combined"]["damaged"])


@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_case_replays(name, monkeypatch):
    """Today's case against the file. In a recording run the case is only
    kept: test_the_file_is_todays writes the file from it."""
    live = _run(name, monkeypatch)
    if cv.recording(FILE):
        return
    stored = cv.load(FILE)["cases"][name]
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])


def test_the_file_is_todays(monkeypatch):
    """The drift test (while the recorder's Python exists): today's whole
    run, as text, is the file's decompressed text; a recording run writes
    it instead (contract_vectors.compare_or_record)."""
    cv.compare_or_record(FILE, _doc(monkeypatch))
