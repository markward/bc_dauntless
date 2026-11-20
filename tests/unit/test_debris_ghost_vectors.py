"""The debris chunks' and rock ghost pairs' vectors (native App layer Stage
11+12, Task 0, R3; spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6 C2 /
C3 and §9 R3).

``tests/fixtures/debris_ghost_vectors.json.gz``: per case of
``tests/helpers/debris_ghost_scenes.CASES`` (chunks spawned with a scripted
tumble, ticking across frame changes with their parent masks released;
cap eviction; ghost pairs released by clearing, by expiry, by a peer gone
(a chunk evicted, a ship dead, a rock out of its set) and by a raise in
the separation test), today's renderer calls, ``EnableCollisionsWith``
calls, duck-peer reads and swallowed errors in order, then every live
chunk's state, the ghost list and the collision masks, frame by frame.
Track C's native chunks (C2) and ghosts (C3) must replay it. Recorded by
``python -m tests.helpers.debris_ghost_scenes --record``; a moved vector
is BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import debris_ghost_scenes as scenes

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

assert _h is not None and hasattr(_h, "combat_coll_chunk_add"), (
    "stale build: rebuild build/ (cmake --build build -j 6)")

FILE = cv.path("debris_ghost_vectors.json.gz")
_RUNS = {}


def _run(name, monkeypatch):
    _RUNS[name] = cv.canon(scenes.run(monkeypatch, scenes.CASES[name]))
    return _RUNS[name]


def _doc(monkeypatch):
    """Today's whole document: every case (each run once per session,
    kept by the per-case test that ran it). A case not run yet runs here,
    after the conftest's per-test reset, so it starts as clean as in its
    own test (the row-less wipe, for one, needs the effect queue empty)."""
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


def _calls(case, kind):
    return [(r["frame"], c) for r in case[1:] for c in r["calls"]
            if c[0] == kind]


def test_the_file_covers_every_chunk_and_ghost_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    cases = doc["cases"]
    text = cv.dumps(doc)
    assert '"<' not in text, "an object, iid or ObjID reached the file " \
        "unlabelled"
    for name, case in cases.items():
        assert [r["frame"] for r in case[1:]] == list(
            range(scenes.CASES[name][1])), name
    # Chunks: the masks released on different frames, hidden and shown
    # across the frame changes, transforms pushed every frame.
    chunks = cases["chunks"]
    released = {}
    for r in chunks[1:]:
        for c in r["chunks"]:
            if not c[5]:
                released.setdefault(c[0], r["frame"])
    assert len(released) == 3 and len(set(released.values())) >= 2, released
    vis = _calls(chunks, "r")
    assert [c for _f, c in vis if c[1] == "set_visible" and c[3] is False]
    assert [c for f, c in vis if c[1] == "set_visible" and c[3] is True]
    # The tumble axis came from the scripted rng: chunks tumble differently.
    tumbles = {tuple(c[4]) for c in chunks[1]["chunks"]}
    assert len(tumbles) == 3
    # Cap: the oldest evicted (destroyed), the cap held, the ghosted rock
    # released by its evicted chunk peer.
    cap = cases["cap"]
    destroyed = [c[2] for _f, c in _calls(cap, "r")
                 if c[1] == "destroy_instance"]
    assert destroyed == ["iid:C0", "iid:C1", "iid:C2"], destroyed
    assert all(len(r["chunks"]) == 32 for r in cap[1:])
    assert ["enable", "O1", "C0", 1] in [c for _f, c in _calls(cap, "enable")]
    # The chunks' native state (review I3): the drawn translation read back
    # every frame, moving with the chunk and shifted by the view change;
    # an evicted chunk's instance gone (None).
    drawn = [cv.dumps(r["instances"]) for r in chunks[1:]
             if not any(c[6] for c in r["chunks"])]     # shown frames
    assert len(drawn) >= 12 and len(set(drawn)) == len(drawn), \
        "a shown chunk's instance did not move"
    evicted = {lab: t for lab, t in cap[1]["instances"]}
    assert evicted["C0"] is None and evicted["C1"] is None
    assert evicted["C2"] is not None
    assert {lab: t for lab, t in cap[3]["instances"]}["C2"] is None
    # Ghosts: every release path, and the fail-open swallow.
    ghosts = cases["ghosts"]
    assert ghosts[1]["ghosts"] and not ghosts[-1]["ghosts"]
    assert ["swallowed", "rock ghost separation", "RuntimeError"] in [
        c for _f, c in _calls(ghosts, "swallowed")]
    stuck = [f for f, c in _calls(ghosts, "enable") if "D1" in c]
    assert stuck and min(stuck) >= 30, "the stuck pair did not expire"
    assert _calls(ghosts, "duck")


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
