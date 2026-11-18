"""Recorded TimeSlice vectors (native App layer Stage 8, Task 8b.4; spec
docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
§4, "Record").

``tests/fixtures/time_slice_vectors.json.gz`` is the ORACLE's trace
(tests/helpers/time_slice_oracle.py, frozen) for every named case of
``time_slice_diff.CASES`` and for seeded op streams in both modes (gc off,
and the gc mode), the seeds chosen by coverage (``diff.vector_seeds``). It
pins the C TimeSlice once the oracle is retired (8.end). Gzipped JSON (the
controller's ruling for large vector files, as 7c's); the drift test
compares the decompressed text, so a different zlib cannot fail it. No path,
time or address is stored: objects appear by label.

Re-record, from the project root, with::

    uv run python -m tests.helpers.time_slice_diff --record \\
        tests/fixtures/time_slice_vectors.json.gz

(or ``DAUNTLESS_TIME_SLICE_RECORD=1`` on the drift test). Never hand-edit it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from tests.helpers import time_slice_diff as diff

_FILE = (Path(__file__).resolve().parents[1] / "fixtures"
         / "time_slice_vectors.json.gz")


def test_the_file_is_what_the_oracle_records():
    """The drift test: the file's text is byte for byte a fresh recording
    from the oracle (so it goes with the oracle at 8.end), and a recording
    is repeatable."""
    fresh = diff.dump_vectors(diff.record_vectors())
    if os.environ.get("DAUNTLESS_TIME_SLICE_RECORD") == "1":
        diff.write_vectors(str(_FILE), fresh)
    assert diff.read_vectors_text(str(_FILE)) == fresh, (
        "time_slice_vectors.json.gz drifted from the oracle: re-record it "
        "(module docstring)")
    assert diff.dump_vectors(diff.record_vectors()) == fresh


def test_the_file_is_clean_and_covers_every_rule():
    text = diff.read_vectors_text(str(_FILE))
    assert "/Users/" not in text and "0x" not in text   # no path, no address
    doc = json.loads(text)
    assert doc["format"] == diff.VECTORS_FORMAT
    assert doc["n_ops"] == diff.VECTOR_N_OPS
    assert sorted(doc["cases"]) == sorted(diff.CASES)
    assert {v["mode"] for v in doc["vectors"]} == set(diff.VECTOR_MODES)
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


def test_record_writes_the_oracle_vectors(tmp_path):
    path = tmp_path / "vectors.json.gz"
    assert diff.main(["--record", str(path), "--ops", "20"]) == 0
    text = diff.read_vectors_text(str(path))
    assert text == diff.dump_vectors(diff.record_vectors(20))
    doc = json.loads(text)
    v = doc["vectors"][0]
    assert v["trace"] == diff.canonical(
        diff.run(v["seed"], "oracle", 20, gc_mode=v["mode"] == "gc"))


def test_canonical_form_keeps_infinities_and_types():
    """A spent one-shot's next fire time is inf, which JSON cannot carry:
    the canonical form tags it, and keeps ints, floats and bools apart."""
    got = diff.canonical(("state", (("P0", 2, 0.5, 1, float("inf"), None),),
                          True, 2.0))
    assert got == ["state", [["P0", 2, 0.5, 1, {"float": "inf"}, None]],
                   True, 2.0]
    assert json.loads(json.dumps(got, allow_nan=False)) == got
    assert diff.canonical(float("-inf")) == {"float": "-inf"}
