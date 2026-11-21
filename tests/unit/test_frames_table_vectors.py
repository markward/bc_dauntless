"""The frames table's vectors (native App layer Stage 11+12, Task 0, R8;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §4
A3 and §9 R8).

``tests/fixtures/frames_table_vectors.json``: per case of
``tests/helpers/frames_table_scenes.CASES`` (regions loaded through their
modules, a region's name on an unmapped set, ``mark_mapped`` by hand,
``SetName`` out of the map, back, onto a region's name and across
systems, ``resolve.reset_cache``), today's ``frames.frame_of`` key class
and anchor per set and ``offset_between`` per ordered pair, step by step.
Track A's frames table on the Set row (A3) must replay it. Recorded by
``python -m tests.helpers.frames_table_scenes --record``; a moved vector
is BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import frames_table_scenes as scenes

FILE = cv.path("frames_table_vectors.json")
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


def _kinds(row):
    return {lab: kind for lab, kind, _a in row["frames"]}


def test_the_file_covers_every_frame_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    text = cv.dumps(doc)
    assert '"<' not in text, "an object reached the file unlabelled"
    zero = [(0.0).hex()] * 3
    ona = doc["cases"]["ona"]
    steps = {r["step"]: r for r in ona[1:]}
    assert [r["step"] for r in ona[1:]] == [
        "init", "mark_mapped Ona3", "rename Ona2 out", "rename Ona2 back",
        "rename Plain onto Ona1", "rename Plain onto Vesuvi4", "reset_cache"]
    sys_ = ["system", "S0"]
    # Two mapped regions share a frame; a region's NAME alone is not mapped.
    assert _kinds(steps["init"]) == {
        "S0": sys_, "S1": sys_, "S2": "own", "S3": "own", "S4": "own"}
    assert _kinds(steps["mark_mapped Ona3"])["S3"] == sys_
    assert _kinds(steps["rename Ona2 out"])["S1"] == "own"
    assert _kinds(steps["rename Ona2 back"])["S1"] == sys_
    assert _kinds(steps["rename Plain onto Ona1"])["S4"] == "own"
    assert steps["reset_cache"]["frames"] == steps[
        "rename Plain onto Vesuvi4"]["frames"]
    # The sibling offset is non-zero; an own frame's anchor is zero; two
    # frames never compare.
    offs = {(a, b): o for a, b, o in steps["init"]["offsets"]}
    assert offs[("S0", "S1")] not in (None, zero)
    assert offs[("S0", "S2")] is None and offs[("S2", "S2")] == zero
    assert [r for r in steps["init"]["frames"] if r[0] == "S2"][0][2] == zero
    two = doc["cases"]["two_systems"]
    first, moved = two[1], two[2]
    assert _kinds(first) == {"S0": ["system", "S0"], "S1": ["system", "S0"],
                             "S2": ["system", "S2"], "S3": "own"}
    # Renamed into Belaruz while mapped: S1 (created before S2) now heads
    # Belaruz's frame.
    assert _kinds(moved)["S1"] == ["system", "S1"]
    assert _kinds(moved)["S2"] == ["system", "S1"]
    assert _kinds(two[3])["S3"] == "own"
    assert _kinds(two[4])["S3"] == ["system", "S1"]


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
    run, as text, is the file's text; a recording run writes it instead
    (contract_vectors.compare_or_record)."""
    cv.compare_or_record(FILE, _doc(monkeypatch))
