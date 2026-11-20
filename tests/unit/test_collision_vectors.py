"""The collision stage's vectors (native App layer Stage 11+12, Task 0, R2;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6
and §9 R2).

``tests/fixtures/collision_vectors.json.gz``: per case of
``tests/helpers/collision_diff.VECTOR_CASES`` (the native differential's
scenes and the directed ones: a planet impact, chunk-ship, chunk-chunk, an
ASK, disabled masks, a handler lowering a later pair's shields mid-walk, a
handler removing a member mid-walk), today's collision stage frame by
frame: the ``_emit_*`` calls and event posts in order, each ``apply_hit``
call's normalised arguments, the hits, every collidable's pose and overlay
after the frame; the counts at the end. Track C (the native inputs,
chunks, ghosts and walk) must replay it. Recorded by
``python -m tests.helpers.collision_diff --record``; a moved vector is
BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
"""
import pytest

import App

from tests.helpers import collision_diff as cd
from tests.helpers import contract_vectors as cv

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

assert _h is not None and hasattr(_h, "combat_coll_begin"), (
    "stale build: rebuild build/ (cmake --build build -j 6)")

FILE = cv.path("collision_vectors.json.gz")
_RUNS = {}


def _run(name, monkeypatch):
    build, frames = cd.VECTOR_CASES[name]
    _RUNS[name] = cv.canon(cd.record(monkeypatch, build, frames))
    return _RUNS[name]


def _doc(monkeypatch):
    """Today's whole document: every case (each run once per session,
    kept by the per-case test that ran it). A case not run yet runs here,
    after the conftest's per-test reset, so it starts as clean as in its
    own test (the row-less wipe, for one, needs the effect queue empty)."""
    for name in cd.VECTOR_CASES:
        if name not in _RUNS:
            import tests.conftest as conftest
            conftest._reset_leakable_engine_globals()
            with monkeypatch.context() as mp:
                _run(name, mp)
    return {"format": cd.VECTOR_FORMAT,
            "cases": {n: _RUNS[n] for n in cd.VECTOR_CASES}}


def _covered(monkeypatch):
    """What the completeness test checks: the file, or in a recording run
    (DAUNTLESS_CONTRACT_RECORD names it) today's document, which that run
    writes (test_the_file_is_todays)."""
    if cv.recording(FILE):
        return cv.canon(_doc(monkeypatch))
    return cv.load(FILE)


def _frames(case):
    return case[1:-1]


def _calls(case, kind):
    return [(row["frame"], c) for row in _frames(case)
            for c in row["calls"] if c[0] == kind]


def _kw(call):
    return dict(call[2])


def test_the_file_covers_every_collision_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == cd.VECTOR_FORMAT
    assert sorted(doc["cases"]) == sorted(cd.VECTOR_CASES)
    cases = doc["cases"]
    text = cv.dumps(doc)
    assert '"<' not in text, "an object reached the file unlabelled"
    for name, case in cases.items():
        assert [r["frame"] for r in _frames(case)] == list(
            range(cd.VECTOR_CASES[name][1])), name
        assert case[-1]["refusals"]["no_row"] == 0, name
    # Ship-ship: the emit order per impact (planet, cloaked, object), all
    # posts before the damage, A's damage before B's.
    head = cases["head_on"]
    impact = [c for _f, c in _calls(head, "emit")]
    assert impact[:3] and [c[1] for c in impact[:3]] == list(cd.EMITS)
    first = [c for c in _frames(head)[[r["frame"] for r in _frames(head)
                                       if r["hits"]][0]]["calls"]]
    kinds = [c[0] for c in first]
    assert kinds.index("apply_hit") > max(
        i for i, k in enumerate(kinds) if k == "event")
    # A planet impact posts ET_PLANET_COLLISION before the object events
    # and before the damage.
    planet = cases["planet_impact"]
    events = [c[1] for _f, c in _calls(planet, "event")]
    assert App.ET_PLANET_COLLISION in events
    # A grind: damage with no events (decal_dent 0.0).
    grind = cases["grind"]
    dents = [_kw(c)["decal_dent"] for _f, c in _calls(grind, "apply_hit")]
    assert dents.count(["f", (0.0).hex()]) > 40 and not _calls(grind, "event")
    # Chunks: chunk-ship damage on the ship, chunk-chunk contact, no events.
    strike = cases["chunk_strike"]
    assert _calls(strike, "apply_hit") and not _calls(strike, "event")
    cc = cases["chunk_chunk"]
    assert [h for r in _frames(cc) for h in r["hits"]
            if h[0].startswith("C") and h[1].startswith("C")]
    # ASK: pairs handed to Python.
    assert cases["ask"][-1]["counts"]["asks"] > 0
    assert cases["far_rock"][-1]["counts"]["asks"] == 0
    # Masks: the exempted pair touches only once the mask is lifted.
    masks = cases["masks"]
    names = masks[0]["names"]
    a = [k for k, v in names.items() if v == "A"][0]
    hit_a = [f for f, c in _calls(masks, "apply_hit") if c[1][0] == a]
    assert hit_a and min(hit_a) >= 12, hit_a
    off = [k for k, v in names.items() if v == "Off"][0]
    assert not [c for _f, c in _calls(masks, "apply_hit") if c[1][0] == off]
    # The handler lowering shields: the later pair, met in the same frame
    # (the rock is hit), never gives the ship a shielded hit (it would
    # without the handler: the scene's docstring).
    hs = cases["handler_shields"]
    names = hs[0]["names"]
    shielded = [k for k, v in names.items() if v == "Shielded"][0]
    rock = [k for k, v in names.items() if v == "Rock"][0]
    assert [f for f, c in _calls(hs, "apply_hit") if c[1][0] == rock][0] == 0
    assert not [c for _f, c in _calls(hs, "apply_hit")
                if c[1][0] == shielded and _kw(c)["bypass_shields"] is False]
    # The handler removing C: its exit is posted mid-walk; C's own pair
    # still resolves that frame, and C meets nothing after it.
    hr = cases["handler_removes"]
    c_lab = [k for k, v in hr[0]["names"].items() if v == "C"][0]
    assert {f for f, c in _calls(hr, "apply_hit") if c[1][0] == c_lab} == {0}
    # Cross-region: a shield point shifted back into B's region.
    assert _calls(cases["rock_first_cross_region"], "apply_hit")
    # The mesh scenes (review I2): the trace reached a real mesh, so the
    # damage carries a MESH normal. On the boundary fallback A's normal is
    # the contact normal and B's its exact negative; on a mesh they differ.
    for name in ("mesh_ram", "mesh_rock"):
        hits = _calls(cases[name], "apply_hit")
        assert hits, name
        by_frame = {}
        for f, c in hits:
            by_frame.setdefault(f, []).append(_kw(c)["normal"])
        meshed = 0
        for normals in by_frame.values():
            if len(normals) == 2 and None not in normals:
                a, b = normals
                neg_b = ["pt"] + [x[1:] if x.startswith("-") else "-" + x
                                  for x in b[1:]]
                if a != neg_b:
                    meshed += 1
        assert meshed, "%s: every normal is the contact normal" % name
    assert cases["mesh_ram"][0]["names"] and _calls(
        cases["mesh_rock"], "apply_hit")


@pytest.mark.parametrize("name", sorted(cd.VECTOR_CASES))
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
