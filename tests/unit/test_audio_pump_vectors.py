"""The attached-sound pump's vectors (native App layer Stage 11+12, Task 0,
R4; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§8 E1 and §9 R4).

``tests/fixtures/audio_pump_vectors.json.gz``: per case of
``tests/helpers/audio_pump_scenes.CASES`` (owners moving, ducks with and
without a set; a finished source, a freed owner, a stopped handle, a
re-attach, a late attach; a sibling region, another frame, no view; the
discontinuity guard at exactly c, just under it and far over it, a ship
teleport), today's ``attached_sources.pump`` frame by frame: the null
backend's call log (``set_position`` / ``set_velocity`` per source, in
order) and the attached table. Track E's native table and pump (E1) must
replay it. Recorded by ``python -m tests.helpers.audio_pump_scenes
--record``; a moved vector is BLOCKED after Task 0 (diagnose, then Mark
rules), never re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import audio_pump_scenes as scenes

FILE = cv.path("audio_pump_vectors.json.gz")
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


def _pumped(row):
    """Source labels set_position'd in `row`, in order."""
    return [c[1] for c in row["calls"] if c[0] == "set_position"]


def _vel(row, label):
    return [c[2:] for c in row["calls"]
            if c[0] == "set_velocity" and c[1] == label][0]


def test_the_file_covers_every_pump_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    cases = doc["cases"]
    text = cv.dumps(doc)
    assert '"<' not in text and '"?' not in text, "an unlabelled object"
    for name, case in cases.items():
        assert [r["frame"] for r in case[1:]] == list(
            range(scenes.CASES[name][1])), name
        for r in case[1:]:
            # Only the pump's two calls, a position then a velocity each.
            ops = [c[0] for c in r["calls"]]
            assert set(ops) <= {"set_position", "set_velocity"}, ops
            assert ops == ["set_position", "set_velocity"] * (len(ops) // 2)
    zero = [(0.0).hex()] * 3
    moves = cases["moves"]
    assert all(_pumped(r) == ["H0", "H1", "H2", "H3"] for r in moves[1:])
    assert all(_vel(moves[1], h) == zero for h in ("H0", "H1", "H2", "H3"))
    assert _vel(moves[3], "H1") != zero and _vel(moves[3], "H0") == zero
    # Lifecycle: dropped on frames 2 (finished), 3 (freed), 4 (stopped);
    # the re-attach keeps H3's place with its previous position forgotten
    # (velocity zero again), the late source joins at the end.
    life = cases["lifecycle"]
    assert _pumped(life[1]) == ["H0", "H1", "H2", "H3"]
    assert _pumped(life[3]) == ["H1", "H2", "H3"]
    assert _pumped(life[4]) == ["H2", "H3"]
    assert _pumped(life[5]) == ["H3"]
    assert _vel(life[5], "H3") != zero and _vel(life[6], "H3") == zero
    assert _pumped(life[7]) == ["H3", "H4"]
    # Frames: the sibling region is offset, another frame dropped, no view
    # is raw.
    fr = cases["frames"]
    assert _pumped(fr[1]) == ["H0", "H1", "H3"]
    sib = [c for c in fr[1]["calls"] if c[:2] == ["set_position", "H1"]][0]
    assert sib[2:] != [(-4.0).hex(), (6.0).hex(), (6.0).hex()]
    raw = [c for c in fr[3]["calls"] if c[:2] == ["set_position", "H1"]][0]
    assert raw[2:] == [(-4.0).hex(), (7.0).hex(), (6.0).hex()]
    assert "H4" in _pumped(fr[3])
    # The guard: exactly c zeroed (>=), just under kept, far over zeroed,
    # the teleport zeroed.
    tp = cases["teleport"]
    assert _vel(tp[2], "H0") == zero and _vel(tp[3], "H0") == zero
    assert _vel(tp[2], "H1") != zero and _vel(tp[3], "H1") != zero
    assert _vel(tp[4], "H0") == zero and _vel(tp[4], "H2") == zero
    assert _vel(tp[5], "H2") != zero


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
