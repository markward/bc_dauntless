"""The per-step ship scan's vectors (native App layer Stage 11+12, Task 0,
R7; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§5 B2 and §9 R7).

``tests/fixtures/step_scan_vectors.json.gz``: per case of
``tests/helpers/step_scan_scenes.CASES`` (ships and rocks across an
unmapped set and two regions of one system, a ship added and one moved
between sets after the tick's list was taken, a ship leaving its set and
one deleted mid-tick, a row-less ship), today's ``combat_step_dump()``
after each scan: the kept ships and their list indices, the excluded
rows, the sets, the frame table, and the exclusion counts. Track B's
native step scan over the Ships roster (B2) must replay it. Recorded by
``python -m tests.helpers.step_scan_scenes --record``; a moved vector is
BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import step_scan_scenes as scenes

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

assert _h is not None and hasattr(_h, "combat_step_dump"), (
    "stale build: rebuild build/ (cmake --build build -j 6)")

FILE = cv.path("step_scan_vectors.json.gz")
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


def test_the_file_covers_every_scan_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    text = cv.dumps(doc)
    assert '"<' not in text and '"gone"' not in text, "an unlabelled row"
    for name, case in doc["cases"].items():
        assert [r["scan"] for r in case[1:]] == list(
            range(scenes.CASES[name][1])), name
        assert all(r["ok"] and r["taken"] for r in case[1:]), name
    fleet = doc["cases"]["fleet"]
    names = {v: k for k, v in fleet[0]["names"].items()}
    rocks = {names[n] for n in ("ARock", "ORock", "Lone")}
    # Rocks are scanned (kept) like ships.
    kept = {s for s, _i in fleet[1]["ships"]}
    assert rocks <= kept
    # Two regions of one system share a frame key at their own anchors;
    # the unmapped sets are their own.
    frames = {lab: kind for lab, kind, _a in fleet[1]["frames"]}
    assert frames[names["Ona2"]] == names["Ona1"]
    assert frames[names["A"]] == names["A"]
    # A ship added after the list was taken is in the next tick's list
    # only; a ship moved between sets changes the list's order.
    assert names["Late"] not in fleet[2]["list"]
    assert names["Late"] in fleet[3]["list"]
    assert fleet[4]["list"] != fleet[3]["list"]
    assert names["Rocks"] not in fleet[4]["sets"]
    # Mid-tick: the leaver (and the deleted ship) still in the list are
    # kept by today's scan; gone from the next tick's list.
    mid = doc["cases"]["mid_tick"]
    mnames = {v: k for k, v in mid[0]["names"].items()}
    assert mnames["Leaver"] in [s for s, _i in mid[2]["ships"]]
    assert mnames["Leaver"] not in mid[3]["list"]
    assert mnames["Doomed"] in [s for s, _i in mid[4]["ships"]]
    # Row-less: in the list, left out of the scan (no_row), counted.
    rowless = doc["cases"]["rowless"]
    rnames = {v: k for k, v in rowless[0]["names"].items()}
    ghost = rnames["Ghost"]
    assert ghost in rowless[2]["list"]
    assert ghost not in [s for s, _i in rowless[2]["ships"]]
    assert rowless[2]["counts"]["no_row"] == 1
    assert rowless[3]["counts"]["no_row"] == 2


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
