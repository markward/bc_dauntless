"""The proximity table build's vectors (native App layer Stage 11+12, Task
0, R6; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§5 B3 and §9 R6).

``tests/fixtures/proximity_build_vectors.json.gz``: per case of
``tests/helpers/proximity_build_scenes.CASES``, today's

* built table after each step of directed check lists (an object listed
  twice under two trigger types, explicit, anchorless and self-located
  checks and bodies, a set with no manager, the doors between passes):
  its rows in order (check, object, anchor, where, r2, want, the
  transform slots the store reads), its levels and whether the pass
  rebuilt it;
* the proximity epoch across a scripted death of a ship running an SDK
  FedAttack tree (``ship_death.begin``, the throes' end, ``_remove``; or
  ``begin`` then ``retire``): the epoch's moves and the doors called.

Track B's C build (B3) must replay it. Recorded by
``python -m tests.helpers.proximity_build_scenes --record``; a moved
vector is BLOCKED after Task 0 (diagnose, then Mark rules), never
re-recorded.

The recorders' Python (the deleted engine bodies they recorded) is gone
(Stage 11+12 Task P): the vectors can no longer be re-recorded, so the
whole-file drift test is retired and every replay below is the contract.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import proximity_build_scenes as scenes

FILE = cv.path("proximity_build_vectors.json.gz")


def _run(name, monkeypatch):
    return cv.canon(scenes.run(monkeypatch, scenes.CASES[name]))


def _covered(monkeypatch):
    """What the completeness test checks: the file."""
    return cv.load(FILE)


def test_the_file_covers_every_build_path(monkeypatch):
    doc = _covered(monkeypatch)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]
    assert doc["format"] == scenes.FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.CASES)
    text = cv.dumps(doc)
    assert '"<' not in text, "an object reached the file unlabelled"
    d = doc["cases"]["directed"]
    names = {v: k for k, v in d[0]["names"].items()}
    steps = {r["step"]: r for r in d[1:]}
    # The first pass builds, then drops its table: the build's lazy
    # manager (set E) and the explicit check's first Evaluate (its anchor
    # property) are doors.
    assert steps["init"]["table"] is None
    assert steps["init"]["pass_moved_epoch"] > 0
    built = steps["quiet"]
    rows = built["rows"]
    alpha = names["Alpha"]
    # The doubly-listed object: both C0 rows take its FIRST trigger type.
    c0_alpha = [r for r in rows if r[0] == "C0" and r[1] == alpha]
    assert [r[5] for r in c0_alpha] == [0, 0], c0_alpha
    wants = {r[5] for r in rows}
    assert wants == {0, 1, 2, 3}, wants          # inside/outside/always/never
    assert any(r[1] == "WHOLE" for r in rows)
    assert any(r[6] == 0 and r[7] == 0 for r in rows)
    assert any(r[6] == "C2" for r in rows), "anchorless check not centred"
    assert [lv[1] for lv in built["levels"]] == [4, 1, 0]
    # The re-arm patches the table in place; the doors rebuild it.
    assert steps["retrigger"]["table"] == built["table"]
    assert [r[5] for r in steps["retrigger"]["rows"]
            if r[0] == "C0" and r[1] == alpha] == [1, 1]
    seen = {built["table"]}
    for name in ("radius", "remove", "new set", "anchor"):
        assert steps[name]["step_doors"], name
        assert steps[name]["table"] not in seen, name
        seen.add(steps[name]["table"])
    assert len(steps["new set"]["levels"]) == 4
    # The death (spec §5 B3, measured here): the tree's proximity sphere
    # moves the epoch when it is built and when the tree is released at
    # the throes' end (or retire); the end-of-linger removal moves nothing.
    for name, end in (("death_advance", "throes end"),
                      ("death_retire", "retire")):
        rows = {r["step"]: r for r in doc["cases"][name]}
        assert rows["ai"]["epoch"] > 0 and "touch" in rows["ai"]["doors"]
        assert rows["begin"]["epoch"] == rows["ai"]["epoch"]
        assert rows[end]["epoch"] > rows["begin"]["epoch"]
        assert "touch" in rows[end]["doors"]
    adv = {r["step"]: r for r in doc["cases"]["death_advance"]}
    assert adv["remove"]["epoch"] == adv["throes end"]["epoch"]
    assert adv["remove"]["doors"] == []


@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_case_replays(name, monkeypatch):
    """Today's case against the file."""
    live = _run(name, monkeypatch)
    stored = cv.load(FILE)["cases"][name]
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])


@pytest.mark.parametrize("name,end", [("death_advance", "throes end"),
                                      ("death_retire", "retire")])
def test_proximity_epoch_moves_on_death(name, end, monkeypatch):
    """B3 (spec §5 B3, corrected by R6): across a scripted death the epoch
    moves where R6 recorded it, and nowhere else. The ConditionInRange's
    proximity sphere moves it when the tree is built (``touch``); the
    tree's release at the throes' end (or ``retire``) moves it again
    through ``touch`` (ProximityCheck.RemoveAndDelete); the end-of-linger
    removal (``ship_death._remove``) calls no proximity door and moves
    nothing. (The spec's "a death moves the epoch twice", the second
    through the set removal's ``touch_sets``, is not today's behaviour.)"""
    rows = {r["step"]: r for r in cv.canon(
        scenes.run(monkeypatch, scenes.CASES[name]))}
    assert rows["ai"]["epoch"] > 0 and "touch" in rows["ai"]["doors"]
    assert rows["begin"]["epoch"] == rows["ai"]["epoch"]
    assert rows["begin"]["doors"] == []
    assert rows[end]["epoch"] > rows["begin"]["epoch"]
    assert "touch" in rows[end]["doors"]
    assert "touch_sets" not in rows[end]["doors"]
    if "remove" in rows:
        assert rows["remove"]["epoch"] == rows[end]["epoch"]
        assert rows["remove"]["doors"] == []
