"""Every isinstance native code asks, read from the source
(tests/unit/test_isinstance_guard.py's parser; checkpoint A sweep A9d,
Ruling CPA-44). No build, no import of the engine.

A site is a call of ``PyObject_IsInstance(...)`` or of pybind's two-argument
``isinstance(obj, cls)`` (which calls it). pybind's ``isinstance<T>(obj)``
is not one: for a pybind class its caster checks the real type again at the
cast, and for ``py::str`` / ``py::dict`` / ``py::int_`` it is CPython's own
``Py*_Check``.

Fails closed: a use of either name that is not a call with balanced
arguments (its address taken, a macro body cut short) is a problem, which
the guard reports. Comments and string / char literals are blanked first
(offsets kept), so a site in a comment never counts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "native" / "src"
SUFFIXES = {".cc", ".h", ".cpp", ".hpp", ".mm", ".inc", ".def"}

_BLANK = re.compile(
    r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
_NAME = re.compile(r"\b(PyObject_IsInstance|isinstance)\b")


@dataclass(frozen=True)
class Site:
    path: str    # relative to the project root, '/'-separated
    line: int
    call: str    # "PyObject_IsInstance" | "isinstance"
    args: str    # the argument text, whitespace collapsed


def blank(text):
    """`text` with comments and literals replaced by spaces (newlines and
    offsets kept)."""
    return _BLANK.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)


def _balanced(code, open_at):
    """The offset just past the parenthesis that closes the one at
    `open_at`, or -1."""
    depth = 0
    for i in range(open_at, len(code)):
        c = code[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def scan_text(path, text):
    """(sites, problems) of one file's text."""
    code = blank(text)
    sites, problems = [], []
    for m in _NAME.finditer(code):
        name = m.group(1)
        line = code.count("\n", 0, m.start()) + 1
        rest = code[m.end():]
        stripped = rest.lstrip()
        if name == "isinstance" and stripped.startswith("<"):
            continue    # pybind's isinstance<T>(obj): see the module docstring
        if not stripped.startswith("("):
            problems.append("%s:%d: %s is named but not called here (an alias, "
                            "its address): the guard cannot follow it"
                            % (path, line, name))
            continue
        open_at = m.end() + (len(rest) - len(stripped))
        end = _balanced(code, open_at)
        if end < 0:
            problems.append("%s:%d: %s(...): unbalanced arguments" % (path, line, name))
            continue
        args = " ".join(text[open_at + 1:end - 1].split())
        sites.append(Site(path, line, name, args))
    return sites, problems


def files():
    return sorted(p for p in SRC.rglob("*") if p.is_file() and p.suffix in SUFFIXES)


def scan():
    sites, problems = [], []
    for p in files():
        rel = p.relative_to(ROOT).as_posix()
        s, pr = scan_text(rel, p.read_text(encoding="utf-8", errors="replace"))
        sites += s
        problems += pr
    return sites, problems
