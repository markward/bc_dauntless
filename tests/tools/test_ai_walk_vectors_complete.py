"""Every AI walk vector has a case, and every case has a vector (native App
layer Stage 7c Task 1; spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10.2).

A CASE is a test of a vector module whose body calls
``ai_walk_vectors.walk_case`` or ``value_case`` (found by parsing the module;
collected by pytest, so a parametrised test is one case per parameter),
named by ``ai_walk_vectors.case_base(<node id>)``; a test that walks a scene
twice has ``#1``, ``#2``, ... vectors besides its own. A vector is a file
under ``tests/fixtures/ai_walk_vectors/``. Collection imports the modules and
runs nothing, so the launch module is collected here too (its two cases are
recorded by ``tools/record_ai_walk_vectors.py --write --launch``).
"""
import ast
import subprocess
import sys
from pathlib import Path

from tests.helpers import ai_walk_vectors as awv

ROOT = Path(__file__).resolve().parents[2]

#: The modules holding vector checks (Stage 7c Task 4: the walk tests
#: themselves, since the walker oracle was retired).
VECTOR_MODULES = (
    "tests/unit/test_ai_walk_vectors.py",
    "tests/unit/test_ai_walk_vectors_launch.py",
    "tests/unit/test_ai_sdk_scripts_vectors.py",
    "tests/unit/test_stage5a_preprocessor_kinds.py",
    "tests/unit/test_ai_node_memos.py",
)
#: The calls that make a test a case.
_CASE_CALLS = ("walk_case", "value_case")


def _calls_a_case(fn):
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr in _CASE_CALLS for n in ast.walk(fn))


def _case_tests(path):
    """The names of `path`'s test functions that walk a case. Only a test
    function may call one (a helper calling it would hide which test it
    names the case of)."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    tests, helpers = set(), []
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                _calls_a_case(fn)):
            if fn in tree.body and fn.name.startswith("test_"):
                tests.add(fn.name)
            else:
                helpers.append(fn.name)
    assert not helpers, "%s: only a test may walk a case: %s" % (path,
                                                                  helpers)
    return tests


def _collected_cases():
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q",
         "-p", "no:cacheprovider", *VECTOR_MODULES],
        cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
    ids = [line for line in out.stdout.splitlines() if "::" in line]
    assert ids, out.stdout
    case_tests = {path: _case_tests(path) for path in VECTOR_MODULES}
    cases = set()
    for i in ids:
        path, name = i.split("::", 1)
        if name.split("[", 1)[0] in case_tests[path]:
            cases.add(awv.case_base(i))
    return cases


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
    """Red until the controller records them at the end of Stage 7c
    (``tools/record_ai_walk_vectors.py --write --launch``, a launch)."""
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


def test_every_vector_module_walks_cases():
    for path in VECTOR_MODULES:
        assert _case_tests(path), path
