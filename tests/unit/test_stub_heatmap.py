import json

from tools import stub_heatmap


def _write(tmp_path, records):
    path = tmp_path / "hits.jsonl"
    with open(path, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    return str(path)


def test_load_runs_missing_file_is_empty(tmp_path):
    runs, skipped = stub_heatmap.load_runs(str(tmp_path / "nope.jsonl"))
    assert runs == [] and skipped == 0


def test_load_runs_skips_and_counts_malformed(tmp_path):
    path = tmp_path / "hits.jsonl"
    with open(path, "w") as f:
        f.write(json.dumps({"attr_hits": {"A\tx": 1}, "bool_sites": {}}) + "\n")
        f.write("{ this is not json\n")
        f.write("\n")  # blank, ignored, not counted as malformed
        f.write(json.dumps(["not", "a", "dict"]) + "\n")  # wrong shape
    runs, skipped = stub_heatmap.load_runs(str(path))
    assert len(runs) == 1
    assert skipped == 2


def test_load_runs_skips_non_dict_attr_hits_value(tmp_path):
    path = tmp_path / "hits.jsonl"
    with open(path, "w") as f:
        f.write(json.dumps({"attr_hits": ["x"]}) + "\n")  # valid JSON, dict rec,
        # but attr_hits value is a list, not a dict -> must be rejected here
        f.write(json.dumps({"attr_hits": {"A\tx": 1}, "bool_sites": {}}) + "\n")
    runs, skipped = stub_heatmap.load_runs(str(path))
    assert skipped == 1
    assert len(runs) == 1
    assert runs[0]["attr_hits"] == {"A\tx": 1}
    # confirm merge only ever sees the surviving, well-shaped run
    m = stub_heatmap.merge(runs)
    assert m["M"] == 1
    assert m["attr"]["A\tx"] == {"total": 1, "runs_seen": 1}


def test_merge_sums_hits_and_counts_coverage(tmp_path):
    path = _write(tmp_path, [
        {"attr_hits": {"TorpedoTube\tGetMaxCharge": 100}, "bool_sites": {"f.py:1": 5}},
        {"attr_hits": {"TorpedoTube\tGetMaxCharge": 50, "A\tx": 3}, "bool_sites": {}},
    ])
    runs, _ = stub_heatmap.load_runs(path)
    m = stub_heatmap.merge(runs)
    assert m["M"] == 2
    assert m["attr"]["TorpedoTube\tGetMaxCharge"] == {"total": 150, "runs_seen": 2}
    assert m["attr"]["A\tx"] == {"total": 3, "runs_seen": 1}
    assert m["bool"]["f.py:1"] == {"total": 5, "runs_seen": 1}


def test_merge_tolerates_missing_coercion_sites_key(tmp_path):
    # Old sidecar lines predate coercion_sites entirely — merge must not KeyError.
    path = _write(tmp_path, [
        {"attr_hits": {"A\tx": 1}, "bool_sites": {}},
    ])
    runs, skipped = stub_heatmap.load_runs(path)
    assert skipped == 0
    assert len(runs) == 1
    m = stub_heatmap.merge(runs)
    assert m["M"] == 1
    assert m["coercion"] == {}


def test_merge_sums_coercion_sites(tmp_path):
    path = _write(tmp_path, [
        {"attr_hits": {}, "bool_sites": {}, "coercion_sites": {"int\tf.py:1": 4}},
        {"attr_hits": {}, "bool_sites": {}, "coercion_sites": {"int\tf.py:1": 2, "float\tg.py:9": 1}},
    ])
    runs, _ = stub_heatmap.load_runs(path)
    m = stub_heatmap.merge(runs)
    assert m["coercion"]["int\tf.py:1"] == {"total": 6, "runs_seen": 2}
    assert m["coercion"]["float\tg.py:9"] == {"total": 1, "runs_seen": 1}


def test_render_states_that_access_only_stub_uses_go_unrecorded():
    # Stage 4d stubs (final review M7): an explicit BC stub is a bound
    # method on access, so `if obj.GetFoo:` is truthy and never reaches the
    # truthiness table. The note is emitted by the generator: prose typed
    # into the heatmap is deleted by the next regeneration.
    text = stub_heatmap.render([], [], {"M": 1, "date_range": None})
    head, table = text.split("## Boolean-test call sites (truthiness risk)")
    assert "access-only" in table.split("|")[0].lower()
