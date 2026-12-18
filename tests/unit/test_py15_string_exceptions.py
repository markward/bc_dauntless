"""Python 1.5 string exceptions (engine/py15/string_exceptions.py), through
the source fixer and the transform, as the SDK loaders run them. No BC
content: each case is a small 1.5 script written here.

The stock site is AI/PlainAI/FollowThroughWarp.py:145-161 (#43)."""
import ast

import pytest

from engine.py15.source import fix_source
from engine.py15.string_exceptions import (Py15StringException,
                                           fix_string_exceptions)


def _run(src, **ns):
    tree = ast.parse(fix_source(src))
    tree = fix_string_exceptions(tree)
    ast.fix_missing_locations(tree)
    g = dict(ns)
    exec(compile(tree, "<py15>", "exec"), g)
    return g


def _dump(src):
    return ast.dump(ast.parse(fix_source(src)))


def _fixed_dump(src):
    return ast.dump(fix_string_exceptions(ast.parse(fix_source(src))))


def test_raise_and_except_the_same_local_string():
    # FollowThroughWarp's shape: the name is bound inside the function.
    g = _run(
        "def f():\n"
        "\tNoPlacement = 'No destination placement info'\n"
        "\ttry:\n"
        "\t\traise NoPlacement\n"
        "\texcept NoPlacement:\n"
        "\t\treturn 'caught'\n"
        "\treturn 'missed'\n")
    assert g["f"]() == "caught"


def test_module_level_string_raised_in_a_function():
    g = _run(
        "Error = 'my error'\n"
        "def f():\n"
        "\ttry:\n"
        "\t\traise Error\n"
        "\texcept Error:\n"
        "\t\treturn 1\n")
    assert g["f"]() == 1


def test_different_strings_do_not_match():
    g = _run(
        "A = 'a'\n"
        "B = 'b'\n"
        "def f():\n"
        "\ttry:\n"
        "\t\traise A\n"
        "\texcept B:\n"
        "\t\treturn 'wrong'\n")
    with pytest.raises(Py15StringException) as info:
        g["f"]()
    assert info.value.string == "a"


def test_tuple_except_matches_a_string_among_classes():
    g = _run(
        "Error = 'my error'\n"
        "def f(which):\n"
        "\ttry:\n"
        "\t\tif which: raise Error\n"
        "\t\telse: raise KeyError, 'k'\n"
        "\texcept (KeyError, Error):\n"
        "\t\treturn 'caught'\n")
    assert g["f"](1) == "caught"
    assert g["f"](0) == "caught"


def test_raise_with_value_binds_the_value():
    g = _run(
        "Error = 'my error'\n"
        "def f():\n"
        "\ttry:\n"
        "\t\traise Error, 42\n"
        "\texcept Error, e:\n"
        "\t\treturn e\n")
    assert g["f"]() == 42


def test_raise_without_value_binds_none():
    g = _run(
        "Error = 'my error'\n"
        "def f():\n"
        "\ttry:\n"
        "\t\traise Error\n"
        "\texcept Error, e:\n"
        "\t\treturn e\n")
    assert g["f"]() is None


def test_a_class_in_a_rewritten_clause_is_unchanged():
    # `Error` is a string-bound name, so the clause is rewritten; a class
    # caught by it still binds the INSTANCE, and `raise Cls, v` still
    # builds Cls(v).
    g = _run(
        "Error = 'my error'\n"
        "def f():\n"
        "\ttry:\n"
        "\t\traise KeyError, 'k'\n"
        "\texcept (Error, KeyError), e:\n"
        "\t\treturn e\n")
    e = g["f"]()
    assert isinstance(e, KeyError) and e.args == ("k",)


def test_an_uncaught_string_exception_reports_its_string_and_value():
    g = _run("Error = 'my error'\ndef f(): raise Error, 'detail'\n")
    with pytest.raises(Py15StringException) as info:
        g["f"]()
    assert info.value.string == "my error"
    assert str(info.value) == "my error: detail"


def test_a_literal_string_raise():
    g = _run(
        "def f():\n"
        "\ttry:\n"
        "\t\traise 'boom'\n"
        "\texcept 'boom':\n"
        "\t\treturn 1\n")
    assert g["f"]() == 1


@pytest.mark.parametrize("src", [
    "def f():\n\ttry:\n\t\traise KeyError, 'k'\n\texcept KeyError, e:\n\t\treturn e\n",
    "def f():\n\ttry:\n\t\tpass\n\texcept (AttributeError, ImportError):\n\t\tpass\n",
    "def f(x):\n\traise x\n",
    "def f():\n\ttry:\n\t\tpass\n\texcept:\n\t\traise\n",
    # A string-bound name in ANOTHER function does not reach this one.
    "def g():\n\tE = 'e'\ndef f(E):\n\traise E\n",
])
def test_code_without_string_exceptions_is_untouched(src):
    assert _fixed_dump(src) == _dump(src)


def test_nothing_is_added_to_the_module_namespace():
    g = _run(
        "Error = 'my error'\n"
        "def f():\n"
        "\ttry:\n"
        "\t\traise Error\n"
        "\texcept Error:\n"
        "\t\treturn 1\n")
    g["f"]()
    assert set(g) - {"__builtins__"} == {"Error", "f"}


def test_the_only_stock_module_it_changes_is_follow_through_warp():
    """Scope proof over every retail .pyc, lifted as the loaders lift it:
    the transform rewrites FollowThroughWarp and nothing else, so no stock
    preprocessor's code moves (the native preprocessors mirror the loader's
    transforms; an unchanged tree needs no A/B)."""
    from engine import py15
    from tests.helpers.bc_assets import require_game_dir
    scripts = require_game_dir("scripts")
    changed, seen = [], 0
    for pyc in sorted(scripts.rglob("*.pyc")):
        try:
            tree = py15.lift_file(pyc)
        except py15.Py15Unsupported:
            continue
        seen += 1
        before = ast.dump(tree)
        if ast.dump(fix_string_exceptions(tree)) != before:
            changed.append(pyc.relative_to(scripts).as_posix())
    assert seen >= 1201
    assert changed == ["AI/PlainAI/FollowThroughWarp.pyc"]
