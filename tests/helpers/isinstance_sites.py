"""Every isinstance native code asks, read from the source
(tests/unit/test_isinstance_guard.py's parser; checkpoint A sweep A9d,
Ruling CPA-44). No build, no import of the engine.

A site is a call of ``PyObject_IsInstance(...)``, of pybind's two-argument
``isinstance(obj, cls)`` (which calls it), or of one of ``WRAPPERS`` (a
function that asks isinstance about a class its caller names). Each is read
with the name of the function it is written in. pybind's ``isinstance<T>(obj)``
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

from tests.helpers import host_sources

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "native" / "src"
SUFFIXES = {".cc", ".h", ".cpp", ".hpp", ".mm", ".inc", ".def"}

_BLANK = re.compile(
    r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
_NAME = re.compile(r"\b(PyObject_IsInstance|isinstance)\b")
# A definition that starts in column 0: its text up to the first `{` or `;`.
_HEAD = re.compile(r"^[A-Za-z_][^\n;{]*(?:\n[^\n;{]*)*?[;{]", re.M)
_NOT_A_FUNCTION = re.compile(r"(namespace|struct|class|enum|union|using|typedef|extern)\b")

#: The functions that ask isinstance for their CALLER, with the class as a
#: parameter: (file, name). A call of one is a site like the isinstance
#: inside it -- which class it is asked about, and what the caller reads
#: next, is decided at the call (A9d fix round 1, I2). A call is matched in
#: the wrapper's file; one of the split set's (host_sources.SPLIT: the files
#: host_bindings.cc is split into) in any of them (Ruling H-28).
WRAPPERS = {
    ("native/src/host/ships_native.cc", "isa"),
    ("native/src/host/collision_stops.cc", "is_chunk"),
    ("native/src/host/set_index_bindings.cc", "is_instance"),
    ("native/src/host/class_facts.cc", "instance"),
}


@dataclass(frozen=True)
class Site:
    path: str      # relative to the project root, '/'-separated
    line: int
    function: str  # the enclosing column-0 definition's name ("" for none)
    head: str      # that definition's text up to its opening brace
    call: str      # "PyObject_IsInstance" | "isinstance" | a wrapper's name
    args: str      # the argument text, whitespace collapsed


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


def functions(code):
    """[(offset of its head, offset of its opening brace, name, head text)]
    of every function defined from column 0 in `code` (blanked text), in
    order. The name is the last
    identifier before the first parenthesis (``Mirror::alloc`` reads
    "alloc"). A site's enclosing function is the last one that opens
    before it: a lambda or a nested block belongs to the function it is
    written in, and a site before any definition (a macro body at the top
    of a file) to "". This only has to be the same answer every time, and
    to change when the site moves to another function."""
    out = []
    for m in _HEAD.finditer(code):
        head = m.group()
        if head.endswith(";") or "(" not in head or _NOT_A_FUNCTION.match(head):
            continue
        name = re.search(r"([A-Za-z_~]\w*)\s*\($", head[:head.index("(") + 1])
        if name:
            out.append((m.start(), m.end() - 1, name.group(1), head))
    return out


def _enclosing(funcs, offset):
    """(the enclosing function's name, its head text, whether `offset` is
    in a function's own head: its name and parameter list)."""
    name, text = "", ""
    for head, brace, fn, head_text in funcs:
        if head > offset:
            break
        if offset < brace:
            return fn, head_text, True
        name, text = fn, head_text
    return name, text, False


def scan_text(path, text, wrappers=WRAPPERS):
    """(sites, problems) of one file's text."""
    code = blank(text)
    funcs = functions(code)
    split = set(host_sources.rels())
    mine = {name for (file, name) in wrappers
            if file == path or (file in split and path in split)}
    names = _NAME if not mine else re.compile(
        r"\b(PyObject_IsInstance|isinstance|%s)\b" % "|".join(sorted(mine)))
    sites, problems = [], []
    for m in names.finditer(code):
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
        function, head, in_head = _enclosing(funcs, m.start())
        if name in mine and in_head and function == name:
            continue    # the wrapper's own definition (its parameter list)
        args = " ".join(text[open_at + 1:end - 1].split())
        sites.append(Site(path, line, function, head, name, args))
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


_CLASS_ARG = re.compile(
    r"(?:reinterpret_cast<PyObject\s*\*>\()?(\w+)(?:\.get\(\)|\.ptr\(\)|\.p)?\)?")


def wrapper_shaped(site):
    """Whether `site` is an isinstance whose CLASS is a parameter of the
    function it is written in (``cls``, ``cls.get()``, ``cls.ptr()``): that
    function asks isinstance for its caller, so its call sites are where
    the question is really decided and it belongs in WRAPPERS."""
    if site.call in {name for (_file, name) in WRAPPERS} or "," not in site.args:
        return False
    cls = site.args.rsplit(",", 1)[1].strip()
    m = _CLASS_ARG.fullmatch(cls)
    if not m or "(" not in site.head:
        return False
    params = site.head[site.head.index("("):]
    return re.search(r"\b%s\b" % re.escape(m.group(1)), params) is not None
