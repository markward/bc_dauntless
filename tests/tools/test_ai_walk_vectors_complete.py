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


def test_every_case_has_a_vector_and_every_vector_a_case():
    cases = _collected_cases()
    vectors = _vector_cases()
    bases = {v.split("#", 1)[0] for v in vectors}
    assert not cases - bases, "cases without a vector (record them with " \
        "tools/record_ai_walk_vectors.py): %s" % sorted(cases - bases)
    assert not bases - cases, "vectors without a case: %s" % sorted(
        bases - cases)


def test_a_second_walk_vector_follows_its_first():
    vectors = _vector_cases()
    for v in vectors:
        if "#" in v:
            base, n = v.split("#", 1)
            assert base in vectors and int(n) >= 1, v
            assert int(n) == 1 or "%s#%d" % (base, int(n) - 1) in vectors, v
