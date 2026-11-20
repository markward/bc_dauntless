"""The contact distances' vectors (native App layer Stage 11+12, Task 0, R5;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §8
E2 and §9 R5).

``tests/fixtures/contact_refresh_vectors.json.gz``: per case of
``tests/helpers/contact_refresh_scenes.CASES`` (an observer among ships,
one inside its radius, a planet and a ship of another set whose records
are kept, a ship leaving the set and coming back, the observer moving;
the early returns: no observer, no records, an observer in no set; a
row-less ship), today's ``perception.refresh_distances`` frame by frame:
each record's ship, surface distance and flags, and whether the tuple and
each record are the ones passed. Track E's ``_h.contacts_refresh`` (E2)
must replay it. Recorded by
``python -m tests.helpers.contact_refresh_scenes --record``; a moved vector
is BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import contact_refresh_scenes as scenes

FILE = cv.path("contact_refresh_vectors.json.gz")
_RUNS = {}


def _run(name, monkeypatch):
    _RUNS[name] = cv.canon(scenes.run(monkeypatch, scenes.CASES[name]))
    return _RUNS[name]


def _doc(monkeypatch):
    """Today's whole document: every case (each run once per session,
    kept by the per-case test that ran it). A case not run yet runs here,
    after the conftest's per-test reset, so it starts as clean as in its
    own test (the row-less wipe needs the effect queue empty)."""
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


def _by_ship(row):
    return {r[0]: r for r in row["records"]}


def test_the_file_covers_every_contact_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    text = cv.dumps(doc)
    assert '"<' not in text, "an object reached the file unlabelled"
    for name, case in doc["cases"].items():
        assert [r["frame"] for r in case[1:]] == list(
            range(scenes.CASES[name][1])), name
    zero = (0.0).hex()
    fleet = doc["cases"]["fleet"]
    names = {v: k for k, v in fleet[0]["names"].items()}
    alpha, big, haven, other = (names[n] for n in (
        "Alpha", "Big", "Haven", "Elsewhere"))
    for row in fleet[1:]:
        assert row["tuple"] == "new"
        assert len(row["records"]) == 6, "a record dropped or added"
        recs = _by_ship(row)
        # A planet (no ship) and another set's ship: the SAME record.
        assert recs[haven][-1] == "same" and recs[other][-1] == "same"
        # Inside its own radius: surface 0.0, re-measured.
        assert recs[big][1] == zero and recs[big][-1] == "new"
    # Alpha out of the set on frames 3-4: kept as it was, then re-measured.
    assert [_by_ship(r)[alpha][-1] for r in fleet[1:]] == [
        "new", "new", "new", "same", "same", "new", "new", "new", "new"]
    assert _by_ship(fleet[4])[alpha][1] == _by_ship(fleet[3])[alpha][1]
    # The flags travel with the record.
    assert {tuple(r[2:6]) for r in fleet[1]["records"]} != {(True,) * 4}
    early = doc["cases"]["no_observer"]
    assert [r["tuple"] for r in early[1:]] == [
        "same", "same", "same", "new", "new"]
    assert early[4]["records"][0][-1] == "new"
    rowless = doc["cases"]["rowless"]
    assert len(rowless[-1]["records"]) == 2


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
