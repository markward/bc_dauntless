"""Recorded TimeSlice vectors (native App layer Stage 8, Task 8b.4; spec
docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
§4, "Record").

``tests/fixtures/time_slice_vectors.json.gz`` is the retired ORACLE's trace
(the frozen Python TimeSlice, deleted at Stage 8.end) for every named case of
``time_slice_diff.CASES`` and for seeded op streams in both modes (gc off,
and the gc mode), the seeds chosen by coverage plus
``time_slice_diff.VECTOR_PINNED_SEEDS``. It pins the C TimeSlice since the
oracle retired. Gzipped JSON (the controller's ruling for large vector
files, as 7c's). No path, time or address is stored: objects appear by
label. It cannot be re-recorded (the oracle is gone); never hand-edit it.
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.helpers import time_slice_diff as diff

_FILE = (Path(__file__).resolve().parents[1] / "fixtures"
         / "time_slice_vectors.json.gz")


def test_the_file_is_clean_and_covers_every_rule():
    text = diff.read_vectors_text(str(_FILE))
    assert "/Users/" not in text and "0x" not in text   # no path, no address
    doc = json.loads(text)
    assert doc["format"] == diff.VECTORS_FORMAT
    assert doc["n_ops"] == diff.VECTOR_N_OPS
    assert sorted(doc["cases"]) == sorted(diff.CASES)
    assert {v["mode"] for v in doc["vectors"]} == set(diff.VECTOR_MODES)
    for mode, seeds in diff.VECTOR_PINNED_SEEDS.items():
        got = {v["seed"] for v in doc["vectors"] if v["mode"] == mode}
        assert set(seeds) <= got, (mode, sorted(set(seeds) - got))
    reach = {mode: set() for mode in diff.VECTOR_MODES}
    for v in doc["vectors"]:
        reach[v["mode"]] |= diff.reach_of(v["seed"], v["mode"], doc["n_ops"])
    missing = [k for k in diff.COVERAGE_KEYS if k not in reach["plain"]]
    assert not missing, missing
    for k in ("gc:forgot_proc", "gc:forgot_owner"):
        assert k in reach["gc"], k
    # Every recorded run lets go of everything (the closing lifetime row).
    for name, trace in doc["cases"].items():
        assert trace[-1] == diff.canonical(diff.EMPTY_END), name
    for v in doc["vectors"]:
        assert v["trace"][-1] == diff.canonical(diff.EMPTY_END), v["seed"]


def test_the_live_engine_replays_every_named_case():
    doc = json.loads(diff.read_vectors_text(str(_FILE)))
    for name, expected in sorted(doc["cases"].items()):
        actual = diff.replay_case(name)
        where = diff.first_difference(expected, actual)
        assert where is None, "%s: %s" % (name, where)


def test_the_live_engine_replays_every_vector():
    doc = json.loads(diff.read_vectors_text(str(_FILE)))
    for v in doc["vectors"]:
        expected, actual = diff.replay_vector(v, doc["n_ops"])
        where = diff.first_difference(expected, actual)
        assert where is None, "%s seed %d: %s" % (v["mode"], v["seed"], where)


def test_canonical_form_keeps_infinities_and_types():
    """A spent one-shot's next fire time is inf, which JSON cannot carry:
    the canonical form tags it, and keeps ints, floats and bools apart."""
    got = diff.canonical(("state", (("P0", 2, 0.5, 1, float("inf"), None),),
                          True, 2.0))
    assert got == ["state", [["P0", 2, 0.5, 1, {"float": "inf"}, None]],
                   True, 2.0]
    assert json.loads(json.dumps(got, allow_nan=False)) == got
    assert diff.canonical(float("-inf")) == {"float": "-inf"}
