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


def test_engine_never_imports_tests():
    bad = []
    for path in sorted(ENGINE.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for line, mod in _offending(tree):
            bad.append("%s:%d imports %s" % (path.relative_to(ENGINE.parent), line, mod))
    assert not bad, "engine/ must not import test oracles:\n" + "\n".join(bad)
