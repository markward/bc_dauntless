"""The combat library builds without CPython (native App layer Stage 11+12
Task A1; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-
design.md §4.2 A1, the CMake guard).

Every released compute is one call into the combat library (`cb::`) or the
transform store (tests/unit/test_native_k1_holds_gil.py guards the call
sites), so what runs with the GIL released is only as Python-free as that
library's build: its CMakeLists names no Python include or link. Comments
are not code (its header comment says the answers match "the Python it
replaces").
"""
import re
from pathlib import Path

CMAKE = (Path(__file__).resolve().parents[2] / "native" / "src" / "combat"
         / "CMakeLists.txt")

_TOKENS = re.compile(r"Python|pybind11|Py_")


def _code(text):
    """`text` with every `#` comment dropped (a `#` inside a quoted string
    is kept)."""
    out = []
    for line in text.splitlines():
        quoted = False
        for i, c in enumerate(line):
            if c == '"':
                quoted = not quoted
            elif c == "#" and not quoted:
                line = line[:i]
                break
        out.append(line)
    return "\n".join(out)


def test_combat_cmake_names_no_python():
    code = _code(CMAKE.read_text())
    assert "add_library(dauntless_combat" in code
    found = sorted(set(_TOKENS.findall(code)))
    assert not found, found


def test_the_guard_sees_a_python_link():
    """The negative control: the same scan finds a Python link line."""
    code = _code('target_link_libraries(dauntless_combat PRIVATE '
                 'Python3::Module pybind11::headers)  # Python\n')
    assert sorted(set(_TOKENS.findall(code))) == ["Python", "pybind11"]
