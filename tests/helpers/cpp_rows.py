"""The raw CPython entries of native/src/host, read from the source.

tests/unit/test_raw_entry_guard.py's parser (checkpoint A sweep A7b, Ruling
CPA-3 D1/D6): every place a C function is handed to CPython -- a
PyMethodDef row, a type slot, a PyGetSetDef getter/setter, a method table
METHOD row -- found by its registration syntax, with the function
expression as written. The test then checks each expression is spelled
through cxx_errors.h's guard. No build, no import of the engine.

Fails closed: whatever looks like a registration but cannot be read (a
table item that is neither a braced row nor a row macro of the same file,
a row too short for its function field, a def type outside a scanned
declaration, a METHOD row not of four fields) is recorded in
Source.problems, which the guard reports.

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
        # What the parser could not read (fail closed: each is a guard
        # failure, never a skip).
        self.problems: list[str] = []

    def problem(self, pos: int, what: str) -> None:
        self.problems.append(f"{self.rel}:{_line(self.raw, pos)} {what}")

    def entry(self, kind, role, key, a, b) -> Entry:
        return Entry(self.rel, _line(self.raw, a), kind, role, key,
                     _collapse(self.raw[a:b]), a, b)

    def text(self, a, b) -> str:
        return _collapse(self.raw[a:b])


# ── PyMethodDef-shaped rows ────────────────────────────────────────────────

_METHODDEF_DECL = re.compile(r"\bPyMethodDef\s+\w+\s*(\[[^\]]*\])?\s*=?\s*\{")
_METHODDEF_EXPR = re.compile(r"\bPyMethodDef\s*\{")
_FIXED_ROW = re.compile(r'\{\s*"[^"]*"\s*,([^{};]{1,400}?),\s*METH_', re.S)


_SENTINEL = re.compile(r"nullptr|NULL|0")


def _row(src: Source, a: int, b: int, kind: str, roles, key=None) -> list[Entry]:
    """One braced row's content src.st[a:b]: an entry per role. Empty braces
    (a value-initialised def) and an all-null row (a table's sentinel) hold
    no function; a row too short to hold every role's field is a problem."""
    fields = split_top(src.st, a, b)
    if not fields or all(_SENTINEL.fullmatch(src.st[x:y].strip()) for x, y in fields):
        return []
    need = max(idx for idx, _role in roles) + 1
    if len(fields) < need:
        src.problem(a, f"a {kind} row with {len(fields)} field(s): the guard reads its "
                       f"function at field {need - 1} -- write every field")
        return []
    key = src.text(*fields[0]) if key is None else key
    return [src.entry(kind, role, key, *fields[idx]) for idx, role in roles]


def _macro_row(src: Source, a: int, b: int, name: str, kind: str, roles) -> list[Entry]:
    """A table item NAME(...): NAME must be a function-like #define in this
    file whose body is one braced row (that body is the row, read for every
    use). Anything else is a problem: the guard cannot see the function."""
    if name not in src.macros:
        src.problem(a, f"{kind} table item {name}(...): not a function-like macro "
                       "#define'd in this file -- the guard cannot read the row")
        return []
    ma, mb = src.macros[name]
    i = src.st.find("{", ma, mb)
    if i < 0:
        src.problem(ma, f"{kind} row macro {name}: its body is not a braced row")
        return []
    return _row(src, i + 1, close_of(src.st, i), kind, roles, key=name)


def _table(src: Source, i: int, j: int, kind: str, roles, single: bool) -> list[Entry]:
    """The braced initialiser src.st[i..j]: one row (`single`, a def or a
    PyMethodDef{...} expression) or a table of rows. A table item that is
    neither a braced row nor a same-file row macro is a problem."""
    if single:
        return _row(src, i + 1, j, kind, roles)
    out = []
    for a, b in split_top(src.st, i + 1, j):
        if src.st[a] == "{":
            out.extend(_row(src, a + 1, close_of(src.st, a), kind, roles))
            continue
        m = re.fullmatch(r"(\w+)\s*\(.*\)", src.st[a:b], re.S)
        if m:
            out.extend(_macro_row(src, a, b, m.group(1), kind, roles))
        else:
            src.problem(a, f'{kind} table item "{src.text(a, b)}": not a braced row or a '
                           "row macro of this file -- the guard cannot read it")
    return out


def method_rows(src: Source) -> list[Entry]:
    """Every PyMethodDef-shaped row's function (field 1): declared tables
    and single defs, PyMethodDef{...} expressions, and any {"name", fn,
    METH_...} row (struct tables such as kTestFixed)."""
    out = []
    covered = []
    for rx in (_METHODDEF_DECL, _METHODDEF_EXPR):
        for m in rx.finditer(src.st):
            i = m.end() - 1
            j = close_of(src.st, i)
            if j < 0:
                src.problem(i, "a PyMethodDef initialiser with no closing brace")
                continue
            covered.append((i, j))
            single = rx is _METHODDEF_EXPR or m.group(1) is None
            out.extend(_table(src, i, j, "methods", ((1, "meth"),), single))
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
    for m in _GETSET_DECL.finditer(src.st):
        i = m.end() - 1
        j = close_of(src.st, i)
        out.extend(_table(src, i, j, "getset", ((1, "get"), (2, "set")),
                          m.group(1) is None))
    return out


# ── Every other mention of a def type ───────────────────────────────────────

_DEF_TOKEN = re.compile(r"\b(PyMethodDef|PyGetSetDef)\b")


def stray_defs(src: Source) -> None:
    """A PyMethodDef / PyGetSetDef the readers above do not scan is a
    problem (a row in a std::array, a vector filled at run time, a struct
    member initialised elsewhere...). Accepted: a pointer or reference to
    one (a scanned table's element), a std::span<PyMethodDef> (a view of a
    scanned table), and the shapes the readers scan."""
    readers = {"PyMethodDef": (_METHODDEF_DECL, _METHODDEF_EXPR),
               "PyGetSetDef": (_GETSET_DECL,)}
    for m in _DEF_TOKEN.finditer(src.st):
        after = src.st[m.end():m.end() + 200]
        if re.match(r"\s*(\*|&)", after):
            continue
        if any(rx.match(src.st, m.start()) for rx in readers[m.group(1)]):
            continue  # the very regex its reader scans with
        if (m.group(1) == "PyMethodDef" and re.match(r"\s*>", after)
                and re.search(r"std::span\s*<\s*$", src.st[max(0, m.start() - 40):m.start()])):
            continue
        src.problem(m.start(), f"{m.group(1)} outside a scanned declaration "
                               f'("{_collapse(src.raw[m.start():m.end() + 40])}"): declare the '
                               f"rows as `{m.group(1)} name[] = {{...}}`")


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
            src.problem(i, "a METHOD row with %d field(s), not 4 (class, name, function, "
                           "flags): the guard cannot read it" % len(fields))
            continue
        key = src.text(*fields[0]) + "." + src.text(*fields[1])
        out.append(src.entry("def", "meth", key, *fields[2]))
    return out


def sources() -> list[Source]:
    files = sorted(list(HOST.glob("*.cc")) + list(HOST.glob("*.h")))
    return [Source(p) for p in files]


def def_sources() -> list[Source]:
    return [Source(p) for p in sorted((HOST / "methods").glob("*.def"))]
