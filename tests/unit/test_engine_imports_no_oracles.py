"""No module under engine/ imports a frozen test oracle.

R1 of the C runtime phase 1 clean-up (spec 2026-11-21): a test-only Python
reference lives in tests/helpers/, and production code never reaches into
tests/. Parsed with ``ast`` (not grepped) so an import inside a function,
a ``from tests import helpers`` and a plain ``import tests.helpers.x`` all
count.
"""
import ast
import pathlib

ENGINE = pathlib.Path(__file__).resolve().parents[2] / "engine"


def _offending(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "tests" or a.name.startswith("tests."):
                    yield node.lineno, a.name
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module and (
                    node.module == "tests" or node.module.startswith("tests.")):
                yield node.lineno, node.module


ROOT = ENGINE.parent


def _production_files():
    """engine/ plus the project-root shims (App.py, Foundation.py, ...)."""
    return sorted(ENGINE.rglob("*.py")) + sorted(ROOT.glob("*.py"))


def test_engine_and_root_shims_never_import_tests():
    bad = []
    files = _production_files()
    assert any(p.name == "App.py" for p in files)
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        except (SyntaxError, UnicodeDecodeError) as e:
            bad.append("%s does not parse (%s): the guard cannot vouch for it"
                       % (path.relative_to(ROOT), e))
            continue
        for line, mod in _offending(tree):
            bad.append("%s:%d imports %s" % (path.relative_to(ROOT), line, mod))
    assert not bad, "production code must not import test oracles:\n" + "\n".join(bad)
