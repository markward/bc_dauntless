"""Every AI walk vector has a case, and every case has a vector (native App
layer Stage 7c Task 1; spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10.2).

A CASE is a test of a vector module (collected by pytest, so a parametrised
test is one case per parameter), named by
``ai_walk_vectors.case_base(<node id>)``; a test that walks a scene twice
has ``#1``, ``#2``, ... vectors besides its own. A vector is a file under
``tests/fixtures/ai_walk_vectors/``. Collection imports the modules and runs
nothing, so the launch module is collected here too (its two cases are
recorded by ``tools/record_ai_walk_vectors.py --write --launch``).
"""
import subprocess
import sys
from pathlib import Path

from tests.helpers import ai_walk_vectors as awv

ROOT = Path(__file__).resolve().parents[2]

#: The modules whose tests are vector checks.
VECTOR_MODULES = (
    "tests/unit/test_ai_walk_vectors.py",
    "tests/unit/test_ai_walk_vectors_launch.py",
    "tests/unit/test_ai_sdk_scripts_vectors.py",
    "tests/unit/test_stage5a_preprocessor_kinds_vectors.py",
    "tests/unit/test_ai_node_memos_vectors.py",
)


def _collected_cases():
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q",
         "-p", "no:cacheprovider", *VECTOR_MODULES],
        cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
    ids = [line for line in out.stdout.splitlines() if "::" in line]
    assert ids, out.stdout
    return {awv.case_base(i) for i in ids}


def _vector_cases():
    root = awv.vector_root()
    return {p.parent.name + "/" + p.name[:-len(".json.gz")]
            for p in root.glob("*/*.json.gz")}


def _launch(case):
    return case.split("/", 1)[0] == awv.LAUNCH_GROUP


def test_every_vector_has_a_case():
    bases = {v.split("#", 1)[0] for v in _vector_cases()}
    orphans = bases - _collected_cases()
    assert not orphans, "vectors without a case: %s" % sorted(orphans)


def test_every_non_launch_case_has_a_vector():
    bases = {v.split("#", 1)[0] for v in _vector_cases()}
    missing = {c for c in _collected_cases() - bases if not _launch(c)}
    assert not missing, "cases without a vector (record them with " \
        "tools/record_ai_walk_vectors.py): %s" % sorted(missing)


def test_the_two_launch_cases_have_vectors():
    """Red until the controller records them under the oracle at the end
    of Stage 7c (``tools/record_ai_walk_vectors.py --write --launch``, a
    launch): the only expected red of Task 1."""
    bases = {v.split("#", 1)[0] for v in _vector_cases()}
    launch = {c for c in _collected_cases() if _launch(c)}
    assert len(launch) == 2, launch
    assert not launch - bases, "launch cases without a vector: %s" % sorted(
        launch - bases)


def test_a_second_walk_vector_follows_its_first():
    vectors = _vector_cases()
    for v in vectors:
        if "#" in v:
            base, n = v.split("#", 1)
            assert base in vectors and int(n) >= 1, v
            assert int(n) == 1 or "%s#%d" % (base, int(n) - 1) in vectors, v


def test_the_launch_vectors_are_digests_and_no_other_is():
    """Mark 2026-11-18: the two launch cases are stored as per-tick digests
    (full, they would be 8.2 MB and 4.4 MB); every other case is full."""
    wrong = []
    for case, vector in awv.all_vectors():
        digest = "digests" in vector
        if digest != awv.is_digest_case(case) or (
                digest and "ticks" in vector):
            wrong.append(case)
    assert not wrong, "stored in the wrong form: %s" % wrong
    assert awv.DIGEST_GROUPS == {awv.LAUNCH_GROUP}
