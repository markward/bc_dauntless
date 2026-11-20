"""The render half's vectors (native App layer Stage 11+12, Task 0, R1;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7
and §9 R1).

``tests/fixtures/render_half_vectors.json.gz``: per case of
``tests/helpers/render_half_scenes.CASES`` (realize / teardown / re-insert
/ clear, cloak on and off, running lights with an articulated part, the
warp hide and a frozen frame inside it, a planet, scope crossings with
hysteresis, the player off-frame and a sweep, two mapped regions, the SPV's
Python path, a row-less ship), today's render half frame by frame: every
renderer call in order, the native items' applied ops, the render-feed
inputs, the path counts and refusals, the session map's order, the scope
and warp hides. Track D (the render roster, the hide mask, the native
reconcile) must replay it. Recorded by
``python -m tests.helpers.render_half_scenes --record``; a moved vector is
BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import render_half_scenes as scenes

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

assert _h is not None and hasattr(_h, "render_feed_ships"), (
    "stale build: rebuild build/ (cmake --build build -j 6)")

FILE = cv.path("render_half_vectors.json.gz")
_RUNS = {}


def _run(name, monkeypatch):
    _RUNS[name] = scenes.run(monkeypatch, scenes.CASES[name])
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


def _calls(case, name=None, kind=None):
    return [(row["frame"], c) for row in case[1:] for c in row["calls"]
            if (name is None or c[1] == name)
            and (kind is None or c[0] == kind)]


def test_the_file_covers_every_render_half_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    cases = doc["cases"]
    text = cv.dumps(doc)
    # Labels only: no unnamed object, no machine path, nothing swallowed.
    assert '"<' not in text, "an object reached the file unlabelled"
    assert '"/' not in text, "an absolute path reached the file"
    assert '"swallowed"' not in text
    for name, case in cases.items():
        frames = case[1:]
        assert [r["frame"] for r in frames] == list(
            range(scenes.CASES[name][1])), name
    # Lifecycle: a runtime spawn, a removal, the re-insert at the END of the
    # map, a whole-set teardown and the session clear, each re-realized.
    life = cases["lifecycle"]
    assert len(_calls(life, "destroy_instance")) >= 9
    assert life[7]["roster"][-1][0] == "S2", "re-insert not at the end"
    assert life[5]["roster"] == [["S0", "I0"], ["S1", "I1"], ["S3", "I3"]]
    # Cloak: the enemy pushed while cloaking, hidden and NOT pushed once
    # cloaked; the player pushed at 1.0 cloaked; both shown again after.
    cloak = cases["cloak"]
    pushed = [c for _f, c in _calls(cloak, "set_cloak_ships") if c[2][0]]
    assert pushed
    assert any([["iid", "I0"], ["f", (1.0).hex()]] in c[2][0]
               for c in pushed), "the cloaked player is never pushed at 1.0"
    vis = _calls(cloak, "set_visible")
    assert (any(c[2] == [["iid", "I1"], False] for _f, c in vis)
            and any(f > 0 and c[2] == [["iid", "I1"], True] for f, c in vis))
    # Running lights: the articulated re-send as the wing swings and back.
    resends = [f for f, c in _calls(cases["lights"], "set_running_lights")
               if f > 0]
    assert len(resends) >= 7, resends
    # Warp: hidden hulls, the planet hidden with them, frozen frames with no
    # sync whose hide is re-recorded, the stop frame.
    warp = cases["warp"]
    frozen = [r for r in warp[1:] if not any(
        c[0] == "feed" and c[1] == "render_feed_ships" for c in r["calls"])]
    assert frozen and all(r["warp_hidden"] for r in frozen), "no frozen frame"
    assert [r["frame"] for r in warp[1:] if r["planets"]]
    assert any(r["warp_hidden"] for r in warp[1:])
    # Scope: hysteresis (hidden only past the band), the far ship realized
    # late, the cutscene (player hidden) and its sweep.
    scope = cases["scope"]
    assert [r["scope_hidden"] for r in scope[1:]].count(["I2"]) >= 4
    assert "I0" in scope[17]["scope_hidden"], "player not hidden off-frame"
    assert len(scope[17]["roster"]) == 4 and len(scope[20]["roster"]) == 3
    # Regions: the sibling region's ship carries a non-zero view offset.
    zero = ["f", (0.0).hex()]
    offs = [c[2][3] for _f, c in _calls(cases["regions"], "sim_source", "op")]
    assert any(o != [zero, zero, zero] for o in offs)
    # SPV: the Python item A body and its path changes.
    spv = cases["spv"]
    assert _calls(spv, "set_instance_sim_source", "io")
    assert any(r["counts"]["ships"]["python_ships"] for r in spv[1:])
    assert any(r["counts"]["ships"]["path_changes"] for r in spv[1:])
    # Row-less: refused by every item.
    rowless = cases["rowless"]
    assert all(rowless[-1]["refusals"][i]["no_row"] == 1
               for i in ("cloak", "running_lights", "ships", "glow"))
    # The feed inputs of every item are observed, item E's included.
    for item in ("render_feed_ships", "render_feed_cloak",
                 "render_feed_running_levels", "render_feed_glow_update",
                 "render_feed_emitter_lights", "set_dynamic_lights_budgeted"):
        assert '"%s"' % item in text, item
    # Item E ran natively, its lights reached the native light list (the
    # readback), and moved with the Bird of Prey's swinging wing.
    for name in ("lights", "cloak"):
        assert any(r["counts"]["emitters"]["native_ships"] > 0
                   for r in cases[name][1:]), name
        assert any(r["native"]["dynamic_lights"] for r in cases[name][1:])
    wing = [cv.dumps(r["native"]["dynamic_lights"])
            for r in cases["lights"][2:8]]
    assert len(set(wing)) == len(wing), "item E's wing light did not move"
    # The native state read back every frame: drawn and sim poses, the
    # sibling region's sim pose shifted by the view offset.
    assert all("native" in r and r["native"]["poses"]
               for c in cases.values() for r in c[1:] if r["roster"])


@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_case_replays(name, monkeypatch):
    """Today's case against the file. In a recording run the case is only
    kept: test_the_file_is_todays writes the file from it."""
    live = _run(name, monkeypatch)
    if cv.recording(FILE):
        return
    stored = cv.load(FILE)["cases"][name]
    where = cv.first_difference(stored, cv.canon(live))
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])


def test_the_file_is_todays(monkeypatch):
    """The drift test (while the recorder's Python exists): today's whole
    run, as text, is the file's decompressed text; a recording run writes
    it instead (contract_vectors.compare_or_record)."""
    cv.compare_or_record(FILE, _doc(monkeypatch))
