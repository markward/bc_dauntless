"""The attached-sound pump's vectors (native App layer Stage 11+12, Task 0,
R4; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§8 E1 and §9 R4).

``tests/fixtures/audio_pump_vectors.json.gz``: per case of
``tests/helpers/audio_pump_scenes.CASES`` (owners moving, ducks with and
without a set; a finished source, a freed owner, a stopped handle, a
re-attach, a late play; a sibling region, a ship moving to another frame,
the view moving (stops and a carried source), no view at all; the
discontinuity guard at exactly c, just under it and far over it, a ship
teleport; node reads that raise, return None, a stub or strings, a node
with no GetWorldLocation, a dt-0 frame, attach's early returns), today's
tick_audio attached-source steps frame by frame (``scene_scope.
set_active_frame`` then ``attached_sources.pump``, through the recorder's
``drive_frame``): the null backend's call log (``stop`` /
``set_position`` / ``set_velocity`` per source, in order), the attached
table, ``owner_frame`` per source and the active frame. Track E's native
table and pump (E1) must replay it. Recorded by
``python -m tests.helpers.audio_pump_scenes --record``; a moved vector is
BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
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
            # tick_audio's attached-source calls only: the frame change's
            # stops, then the pump's position-then-velocity pairs.
            ops = [c[0] for c in r["calls"]]
            pump = [o for o in ops if o != "stop"]
            assert ops == ["stop"] * (len(ops) - len(pump)) + pump, ops
            assert pump == ["set_position", "set_velocity"] * (
                len(pump) // 2), ops
            assert [h for h, _f in r["owner_frame"]] == [
                "H%d" % k for k in range(len(r["owner_frame"]))]
    zero = [(0.0).hex()] * 3
    moves = cases["moves"]
    assert all(_pumped(r) == ["H0", "H1", "H2", "H3"] for r in moves[1:])
    assert all(_vel(moves[1], h) == zero for h in ("H0", "H1", "H2", "H3"))
    assert _vel(moves[3], "H1") != zero and _vel(moves[3], "H0") == zero
    assert dict(moves[1]["owner_frame"]) == {
        "H0": ["set", "S0"], "H1": ["set", "S0"], "H2": None,
        "H3": ["set", "S0"]}
    # Lifecycle: dropped on frames 2 (finished), 3 (freed), 4 (stopped);
    # the re-attach keeps H3's place with its previous position forgotten
    # (velocity zero again), the late source joins at the end; a dropped
    # source has no owner frame.
    life = cases["lifecycle"]
    assert _pumped(life[1]) == ["H0", "H1", "H2", "H3"]
    assert _pumped(life[3]) == ["H1", "H2", "H3"]
    assert _pumped(life[4]) == ["H2", "H3"]
    assert _pumped(life[5]) == ["H3"]
    assert _vel(life[5], "H3") != zero and _vel(life[6], "H3") == zero
    assert _pumped(life[7]) == ["H3", "H4"]
    assert dict(life[5]["owner_frame"])["H2"] is None
    # Frames: the sibling region is offset; a ship moving to another frame
    # under the same view is dropped by the pump (its owner frame now
    # None: not attached); the view moving stops every source outside it
    # but carries the one whose owner moved with it.
    fr = cases["frames"]
    sib = [c for c in fr[1]["calls"] if c[:2] == ["set_position", "H1"]][0]
    assert sib[2:] != [(-4.0).hex(), (5.0).hex(), (6.0).hex()]
    assert _pumped(fr[1]) == ["H0", "H1", "H2", "H3", "H4"]
    assert _pumped(fr[2]) == ["H0", "H1", "H3", "H4"]
    assert dict(fr[1]["owner_frame"])["H0"] == ["system", "S0"]
    assert [c for c in fr[4]["calls"] if c[0] == "stop"] == [
        ["stop", "H0"], ["stop", "H1"], ["stop", "H2"], ["stop", "H4"]]
    assert _pumped(fr[4]) == ["H3"] and fr[4]["active"] == ["set", "S2"]
    assert dict(fr[4]["owner_frame"])["H3"] == ["set", "S2"]
    assert _pumped(fr[5]) == ["H3", "H5"]
    # No view: two frames both pumped raw, no stop, active None; viewing
    # one set then stops the other's source.
    nv = cases["no_view"]
    assert nv[1]["active"] is None and _pumped(nv[1]) == ["H0", "H1"]
    raw = [c for c in nv[1]["calls"] if c[:2] == ["set_position", "H1"]][0]
    assert raw[2:] == [(-2.0).hex(), (7.0).hex(), (0.5).hex()]
    assert [c for c in nv[4]["calls"] if c[0] == "stop"] == [["stop", "H1"]]
    assert _pumped(nv[4]) == ["H0"]
    # The guard: exactly c zeroed (>=), just under kept, far over zeroed,
    # the teleport zeroed.
    tp = cases["teleport"]
    assert _vel(tp[2], "H0") == zero and _vel(tp[3], "H0") == zero
    assert _vel(tp[2], "H1") != zero and _vel(tp[3], "H1") != zero
    assert _vel(tp[4], "H0") == zero and _vel(tp[4], "H2") == zero
    assert _vel(tp[5], "H2") != zero
    # The node guards: a node with no GetWorldLocation dropped at once;
    # raising, None, stub and string reads dropped the frame they start;
    # dt 0 zero velocity, the position still kept as previous; attach's
    # early returns add nothing, a stopped handle is detached, a dropped
    # live handle re-attached joins at the end.
    g = cases["guards"]
    names = g[0]["names"]
    assert names["D5"] == "bare" and "H5" not in _pumped(g[1])
    assert _pumped(g[2]) == ["H0", "H1", "H2", "H3", "H4", "H6"]
    assert _pumped(g[3]) == ["H4", "H6"]
    assert g[4]["dt"] == (0.0).hex() and _vel(g[4], "H4") == zero
    assert _vel(g[5], "H4") != zero
    assert [a[0] for a in g[5]["beat_attached"]] == ["H4", "H1"]
    assert [a[0] for a in g[5]["attached"]] == ["H4", "H1"]
    assert _vel(g[5], "H1") == zero and _vel(g[6], "H1") != zero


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
