"""The raw CPython entries of native/src/host, read from the source.

tests/unit/test_raw_entry_guard.py's parser (checkpoint A sweep A7b, Ruling
CPA-3 D1/D6): every place a C function is handed to CPython -- a
PyMethodDef row, a type slot, a PyGetSetDef getter/setter, a method table
METHOD row -- found by its registration syntax, with the function
expression as written. The test then checks each expression is spelled
through cxx_errors.h's guard. No build, no import of the engine.

Text handling: comments and string/char literals are blanked first (the
offsets kept), so a row in a comment or a docstring never counts; names
and expressions are read from the raw text at the same offsets.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / "native" / "src" / "host"


@dataclass(frozen=True)
class Entry:
    """One function position handed to CPython."""
    path: str    # relative to the project root, '/'-separated
    line: int
    kind: str    # "methods" | "slots" | "getset" | "def"
    role: str    # "meth" | a slot name ("tp_dealloc", ...) | "get" | "set"
    key: str     # the row's name (methods, getset), the slot name, or the macro's
    expr: str    # the function expression, whitespace collapsed
    start: int   # offsets of the expression in the file text
    end: int


def strip(text: str) -> str:
    """Blank comments and string / char literals, keeping every offset and
    newline (a literal keeps its quotes)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join("\n" if ch == "\n" else " " for ch in text[i:j]))
            i = j
        elif (c == "R" and text.startswith('R"', i)
              and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_"))):
            k = text.find("(", i)
            delim = text[i + 2:k]
            end = text.find(")" + delim + '"', k)
            j = n if end < 0 else end + len(delim) + 2
            out.append('""' + "".join("\n" if ch == "\n" else " " for ch in text[i + 2:j]))
            i = j
        elif c == '"' or (c == "'" and not (i > 0 and text[i - 1].isalnum()
                                            and i + 1 < n and text[i + 1].isalnum())):
            q = c
            j = i + 1
            while j < n and text[j] != q:
                if text[j] == "\\":
                    j += 1
                if j < n and text[j] == "\n":
                    break
                j += 1
            j = min(j + 1, n)
            out.append(q + " " * max(0, j - i - 2) + (q if j - i >= 2 else ""))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


_OPEN = {"(": ")", "[": "]", "{": "}", "<": ">"}


def close_of(s: str, i: int) -> int:
    """The offset of the bracket closing the one at s[i] (() [] {} only)."""
    o = s[i]
    c = _OPEN[o]
    depth = 0
    for j in range(i, len(s)):
        if s[j] == o:
            depth += 1
        elif s[j] == c:
            depth -= 1
            if depth == 0:
                return j
    return -1


def split_top(s: str, a: int, b: int) -> list[tuple[int, int]]:
    """s[a:b] split at depth-0 commas, counting () [] {} and <> (a row holds
    template-ids: get_op<&A::x, &A::y>); each span trimmed of whitespace."""
    spans = []
    depth = 0
    start = a
    for j in range(a, b):
        ch = s[j]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "<":
            depth += 1
        elif ch == ">" and s[j - 1] != "-":
            depth -= 1
        elif ch == "," and depth == 0:
            spans.append((start, j))
            start = j + 1
    spans.append((start, b))
    out = []
    for x, y in spans:
        while x < y and (s[x].isspace() or s[x] == "\\"):  # a macro's continuation too
            x += 1
        while y > x and (s[y - 1].isspace() or s[y - 1] == "\\"):
            y -= 1
        if x < y:
            out.append((x, y))
    return out


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\\\n", " ", s)).strip()


_DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+(\w+)\(([^)]*)\)", re.M)


def macro_defs(st: str) -> list[tuple[str, int, int]]:
    """Every function-like #define, in order: (name, body start, body end),
    continuations kept."""
    out = []
    for m in _DEFINE.finditer(st):
        a = m.end()
        b = a
        while True:
            nl = st.find("\n", b)
            if nl < 0:
                b = len(st)
                break
            if st[nl - 1] == "\\":
                b = nl + 1
                continue
            b = nl
            break
        out.append((m.group(1), a, b))
    return out


def macros(st: str) -> dict[str, tuple[int, int]]:
    """Function-like macros: name -> the (first) body's span."""
    out = {}
    for name, a, b in macro_defs(st):
        out.setdefault(name, (a, b))
    return out


class Source:
    """One file's raw and stripped text."""

    def __init__(self, path: Path):
        self.path = path
        self.rel = path.relative_to(ROOT).as_posix()
        self.raw = path.read_text(encoding="utf-8")
        self.st = strip(self.raw)
        self.macros = macros(self.st)
        self.macro_defs = macro_defs(self.st)

    def entry(self, kind, role, key, a, b) -> Entry:
        return Entry(self.rel, _line(self.raw, a), kind, role, key,
                     _collapse(self.raw[a:b]), a, b)

    def text(self, a, b) -> str:
        return _collapse(self.raw[a:b])


# ── PyMethodDef-shaped rows ────────────────────────────────────────────────

_METHODDEF_DECL = re.compile(r"\bPyMethodDef\s+\w+\s*(\[[^\]]*\])?\s*=?\s*\{")
_METHODDEF_EXPR = re.compile(r"\bPyMethodDef\s*\{")
_FIXED_ROW = re.compile(r'\{\s*"[^"]*"\s*,([^{};]{1,400}?),\s*METH_', re.S)


def _row_fields(src: Source, a: int, b: int, field: int, kind: str, role_of):
    """One braced row's content s[a:b]: the entry at `field`."""
    fields = split_top(src.st, a, b)
    if len(fields) <= field:
        return []
    out = []
    roles = role_of if isinstance(role_of, tuple) else ((field, role_of),)
    key = src.text(*fields[0]) if fields else ""
    for idx, role in roles:
        if idx < len(fields):
            out.append(src.entry(kind, role, key, *fields[idx]))
    return out


def _macro_row(src: Source, name: str, kind: str, roles, seen: set):
    """A table item NAME(...) whose #define is in this file: its body is the
    row (checked once per macro)."""
    if name not in src.macros or name in seen:
        return []
    seen.add(name)
    a, b = src.macros[name]
    i = src.st.find("{", a, b)
    if i < 0:
        return []
    j = close_of(src.st, i)
    out = []
    fields = split_top(src.st, i + 1, j)
    for idx, role in roles:
        if idx < len(fields):
            out.append(src.entry(kind, role, name, *fields[idx]))
    return out


def _table(src: Source, i: int, j: int, kind: str, roles, seen: set):
    """The braced initialiser src.st[i..j]: a list of rows, or one row."""
    out = []
    k = i + 1
    while k < j and src.st[k].isspace():
        k += 1
    if src.st[k] != "{" and not re.match(r"\w+\s*\(", src.st[k:j]):
        fields = split_top(src.st, i + 1, j)
        key = src.text(*fields[0]) if fields else ""
        for idx, role in roles:
            if idx < len(fields):
                out.append(src.entry(kind, role, key, *fields[idx]))
        return out
    for a, b in split_top(src.st, i + 1, j):
        if src.st[a] == "{":
            c = close_of(src.st, a)
            fields = split_top(src.st, a + 1, c)
            key = src.text(*fields[0]) if fields else ""
            for idx, role in roles:
                if idx < len(fields):
                    out.append(src.entry(kind, role, key, *fields[idx]))
        else:
            m = re.match(r"(\w+)\s*\(", src.st[a:b])
            if m:
                out.extend(_macro_row(src, m.group(1), kind, roles, seen))
    return out


def method_rows(src: Source) -> list[Entry]:
    """Every PyMethodDef-shaped row's function (field 1): declared tables
    and single defs, PyMethodDef{...} expressions, and any {"name", fn,
    METH_...} row (struct tables such as kTestFixed)."""
    out = []
    covered = []
    seen = set()
    for rx in (_METHODDEF_DECL, _METHODDEF_EXPR):
        for m in rx.finditer(src.st):
            i = m.end() - 1
            j = close_of(src.st, i)
            if j < 0:
                continue
            covered.append((i, j))
            out.extend(_table(src, i, j, "methods", ((1, "meth"),), seen))
    for m in _FIXED_ROW.finditer(src.st):
        if any(a <= m.start() <= b for a, b in covered):
            continue
        a, b = m.span(1)
        while src.st[a].isspace():
            a += 1
        while src.st[b - 1].isspace():
            b -= 1
        key = src.text(m.start() + 1, src.st.find(",", m.start()))
        out.append(src.entry("methods", "meth", key, a, b))
    return out


# ── PyGetSetDef ─────────────────────────────────────────────────────────────

_GETSET_DECL = re.compile(r"\bPyGetSetDef\s+\w+\s*(\[[^\]]*\])?\s*=?\s*\{")


def getset_rows(src: Source) -> list[Entry]:
    out = []
    seen = set()
    for m in _GETSET_DECL.finditer(src.st):
        i = m.end() - 1
        j = close_of(src.st, i)
        out.extend(_table(src, i, j, "getset", ((1, "get"), (2, "set")), seen))
    return out


# ── Type slots ──────────────────────────────────────────────────────────────

DATA_SLOTS = {
    "tp_name", "tp_basicsize", "tp_itemsize", "tp_flags", "tp_doc", "tp_methods",
    "tp_members", "tp_getset", "tp_base", "tp_dict", "tp_dictoffset",
    "tp_weaklistoffset", "tp_as_number", "tp_as_sequence", "tp_as_mapping",
    "tp_as_async", "tp_as_buffer", "tp_bases", "tp_mro", "tp_cache",
    "tp_subclasses", "tp_weaklist", "tp_version_tag", "tp_vectorcall_offset",
    "tp_watched",
}

_SLOT_ASSIGN = re.compile(r"[.>]\s*((?:tp|mp|sq|nb|am)_\w+)\s*=(?!=)\s*([^;]+);")
_VECTORCALL = re.compile(r"(?<![\w.])(?:[\w\]\)]+\s*(?:->|\.)\s*)vectorcall\s*=(?!=)\s*([^;]+);")
_TYPE_SLOT = re.compile(r"\{\s*Py_((?:tp|mp|sq|nb|am)_\w+)\s*,\s*([^{}]+?)\s*\}")
_POSITIONAL = {
    "PyMappingMethods": ("mp_length", "mp_subscript", "mp_ass_subscript"),
    "PySequenceMethods": ("sq_length", "sq_concat", "sq_repeat", "sq_item", "was_sq_slice",
                          "sq_ass_item", "was_sq_ass_slice", "sq_contains",
                          "sq_inplace_concat", "sq_inplace_repeat"),
    "PyAsyncMethods": ("am_await", "am_aiter", "am_anext", "am_send"),
}
_AGGREGATE = re.compile(r"\b(PyMappingMethods|PySequenceMethods|PyNumberMethods|"
                        r"PyAsyncMethods)\s+\w+\s*=?\s*\{")
_TYPE_INIT = re.compile(r"\bPyTypeObject\s+\w+\s*=?\s*\{")


def _span_of(src: Source, m, group: int):
    a, b = m.span(group)
    while b > a and src.st[b - 1].isspace():
        b -= 1
    return a, b


def slot_rows(src: Source) -> tuple[list[Entry], list[str]]:
    """Every function-valued type slot: `.slot = fn;`, `x->vectorcall = fn;`,
    `{Py_slot, fn}`, and positional Py*Methods aggregates. Also returns the
    problems no slot spelling can fix (a positional PyTypeObject)."""
    out, problems = [], []
    for m in _SLOT_ASSIGN.finditer(src.st):
        slot = m.group(1)
        if slot in DATA_SLOTS:
            continue
        out.append(src.entry("slots", slot, slot, *_span_of(src, m, 2)))
    for m in _VECTORCALL.finditer(src.st):
        out.append(src.entry("slots", "vectorcall", "vectorcall", *_span_of(src, m, 1)))
    for m in _TYPE_SLOT.finditer(src.st):
        slot = m.group(1)
        if slot in DATA_SLOTS:
            continue
        a, b = _span_of(src, m, 2)
        # A PyType_Slot holds a void*: the function is inside the cast.
        c = re.match(r"reinterpret_cast\s*<\s*void\s*\*\s*>\s*\(", src.st[a:b])
        if c and src.st[b - 1] == ")":
            a, b = a + c.end(), b - 1
        out.append(src.entry("slots", slot, slot, a, b))
    for m in _AGGREGATE.finditer(src.st):
        i = m.end() - 1
        j = close_of(src.st, i)
        names = _POSITIONAL.get(m.group(1))
        fields = split_top(src.st, i + 1, j)
        if fields and names is None:
            problems.append(f"{src.rel}:{_line(src.raw, i)} {m.group(1)}: assign its slots "
                            "by name (the parser reads no positional PyNumberMethods)")
            continue
        for k, (a, b) in enumerate(fields):
            if src.st[a] == ".":
                continue  # designated: `.slot = fn` is read by _SLOT_ASSIGN's shape below
            out.append(src.entry("slots", names[k], names[k], a, b))
    for m in _TYPE_INIT.finditer(src.st):
        i = m.end() - 1
        j = close_of(src.st, i)
        body = src.st[i + 1:j].strip()
        if body and not re.fullmatch(r"PyVarObject_HEAD_INIT\s*\([^()]*\)", body):
            problems.append(f"{src.rel}:{_line(src.raw, i)} PyTypeObject: a positional "
                            "initialiser -- assign slots by name (t.tp_x = ...)")
    return out, problems


# ── The method table's METHOD rows ──────────────────────────────────────────

_METHOD_ROW = re.compile(r"^METHOD\(", re.M)


def def_rows(src: Source) -> list[Entry]:
    out = []
    for m in _METHOD_ROW.finditer(src.st):
        i = m.end() - 1
        j = close_of(src.st, i)
        fields = split_top(src.st, i + 1, j)
        if len(fields) != 4:
            continue
        key = src.text(*fields[0]) + "." + src.text(*fields[1])
        out.append(src.entry("def", "meth", key, *fields[2]))
    return out


def sources() -> list[Source]:
    files = sorted(list(HOST.glob("*.cc")) + list(HOST.glob("*.h")))
    return [Source(p) for p in files]


def def_sources() -> list[Source]:
    return [Source(p) for p in sorted((HOST / "methods").glob("*.def"))]
