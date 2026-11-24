"""Every by-name lookup in native/src/host, read from the source.

tests/unit/test_native_lookup_guard.py's parser (checkpoint A sweep A8c-2,
Ruling OVR-1 option A): every place native code reaches a Python object or
module BY NAME -- a lookup primitive (PyObject_GetAttr*, CallMethod*,
VectorcallMethod, HasAttr*, pybind `.attr(` / getattr / hasattr, a module
import, a module-dict read) and every call of a lookup HELPER -- with the
name resolved to its literal where the source spells one.

A HELPER is a function (or a named lambda) that passes one of its own
PARAMETERS to a primitive, or to another helper, as the name, the module
or the receiver: its own lookup is not a site (its callers are), and its
signature (which argument is the receiver, the module, the name) is
derived here, so a new wrapper is found by the rule, never by a list.

No build, no import of the engine. Text handling as tests/helpers/
cpp_rows.py: comments and literals are blanked first (offsets kept), so a
call in a comment or a string never counts; preprocessor lines are blanked
too for the brace scan (a site inside a #define body is attributed to
"#define NAME").

Name resolution (Site.name; None = UNRESOLVED; a site whose name may be
several -- a ternary, a table -- is one Site per name):
  * a string literal; `c ? a : b` (each arm);
  * `f("X")` / `interned(slot, "X")`, an interner call with a literal;
  * `f()`, a function of the file that interns exactly one literal;
  * an identifier traced in its function to exactly one binding: `x =
    ...("X")`, `Ref x(...("X"))`, `x = <expr>` (the expression resolved), a
    range-for over a braced or named table of rows with one literal each;
    a name declared in the function never falls back to the file;
  * a global (declared at file scope) or a member (`n.x`, `n->x`, `h.s_X`)
    bound anywhere in the file: `x = ...("X")`, `intern(n.x, "X")` /
    `name_of(x, "X")` / an X-macro row `X(n_x, "X")`, a names table row
    `{&n.x, "X"}`; else by position (a struct of names filled by an
    aggregate, or a `{&n.a, ...}` slot array beside a literal array);
  * `x[i]`: every element of x's braced initialiser.
Two different literals for one binding = UNRESOLVED.

Helpers are looked up as C++ would find them, approximately: a named lambda
of the same function, the nearest preceding function of that name in the
file, a function of an included header, one of another file in the
caller's own namespace, and for a qualified call (`callout::mod_attr`,
`mt::call_native`, aliases resolved) the helper whose qualified name ends so.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from pathlib import Path

from tests.helpers.cpp_rows import close_of, split_top, strip

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / "native" / "src" / "host"


@dataclass(frozen=True)
class H:
    """A lookup helper's signature: the argument index of the receiver
    object, of the module name, of the attribute name (None = not a
    parameter); `gated` = the helper asks method_table / the native record
    first, so an App object reaches its C function (its callers are exempt
    from R2)."""
    obj: int | None = None
    mod: int | None = None
    name: int | tuple | None = None   # a tuple when it passes two parameters as names
    gated: bool = False

    @property
    def names(self) -> tuple:
        if self.name is None:
            return ()
        return self.name if isinstance(self.name, tuple) else (self.name,)

    def __str__(self):
        parts = ["%s=%s" % (k, v) for k, v in
                 (("obj", self.obj), ("mod", self.mod), ("name", self.name)) if v is not None]
        return "H(%s)" % ", ".join(parts)


@dataclass(frozen=True)
class Site:
    """One by-name lookup."""
    path: str              # relative to the project root, '/'-separated
    line: int
    function: str          # the enclosing function at file depth
    scope: str             # the innermost function or named lambda
    via: str               # the primitive or the helper called
    kind: str              # "attr" (an attribute read / call) | "import"
    module: str | None     # the module, when the receiver is one by literal
    name: str | None       # the attribute (attr) or module (import) name; None = UNRESOLVED
    expr: str              # the name as written, whitespace collapsed
    param: bool            # the name/module is the scope's own parameter (a helper's lookup)
    helper: tuple | None   # (file, helper) when `via` is a helper
    pos: int


# ── Text ────────────────────────────────────────────────────────────────────


def _code_text(raw: str, st: str) -> str:
    """raw with comments blanked and literals KEPT (bindings are read from
    it): a position is a comment exactly where strip() blanked a non-blank
    character outside a literal."""
    out = list(raw)
    in_lit = None
    i, n = 0, len(raw)
    while i < n:
        c = raw[i]
        if in_lit is None and c in "\"'" and st[i] == c:
            # A literal starts where strip() kept its quote; find its end in st.
            j = i + 1
            while j < n and st[j] != c and st[j] != "\n":
                j += 1
            i = j + 1
            continue
        if st[i] == " " and c not in " \t":
            out[i] = " "
        i += 1
    return "".join(out)


def _blank_pp(st: str) -> str:
    """Preprocessor directives (continuations included) blanked, newlines kept."""
    out = list(st)
    pos = 0
    cont = False
    for ln in st.split("\n"):
        if cont or ln.lstrip().startswith("#"):
            for k in range(pos, pos + len(ln)):
                out[k] = " "
            cont = ln.rstrip().endswith("\\")
        else:
            cont = False
        pos += len(ln) + 1
    return "".join(out)


_DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+(\w+)", re.M)


def _macro_spans(st: str) -> list[tuple[int, int, str]]:
    out = []
    for m in _DEFINE.finditer(st):
        b = m.end()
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
        out.append((m.start(), b, m.group(1)))
    return out


# ── Scopes ──────────────────────────────────────────────────────────────────


@dataclass
class Scope:
    kind: str          # ns | class | fn | var | lambda | block
    name: str
    params: list
    open: int
    close: int = -1
    parent: "Scope | None" = None
    qual: str = ""     # namespace-qualified name (dauntless::host and anonymous dropped)


_IDENT_BEFORE = re.compile(r"((?:[\w~]+\s*::\s*)*(?:operator\s*\S+|[\w~]+))\s*(?:<[^<>()]*>)?\s*$")


def _top_paren(h: str) -> int:
    """The first '(' of `h` outside <> template brackets, or -1."""
    angle = 0
    for i, ch in enumerate(h):
        if ch == "<" and i > 0 and (h[i - 1].isalnum() or h[i - 1] in "_ "):
            if h[i - 1] == " " and not re.search(r"template\s*$", h[:i]):
                continue
            angle += 1
        elif ch == ">" and angle > 0 and h[i - 1] != "-":
            angle -= 1
        elif ch == "(" and angle == 0:
            return i
    return -1


def _params(h: str, i: int) -> list:
    j = close_of(h, i)
    if j < 0:
        return []
    out = []
    for a, b in split_top(h, i + 1, j):
        p = h[a:b]
        eq = _top_eq(p)
        if eq >= 0:
            p = p[:eq]
        p = re.sub(r"\[[^\]]*\]\s*$", "", p).strip()
        m = re.search(r"(\w+)\s*$", p)
        if m and re.search(r"[\w*&>]\s*$", p[:m.start()]):
            out.append(m.group(1))
        else:
            out.append(None)
    return out


def _top_eq(h: str) -> int:
    depth = 0
    for i, ch in enumerate(h):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif (ch == "=" and depth == 0 and h[i + 1:i + 2] != "="
              and h[i - 1:i] not in ("=", "!", "<", ">")):
            return i
    return -1


_LAMBDA = re.compile(r"\[[^\[\]]*\]\s*(?:(\()|(?=\{|mutable|->|$))")


def _lambda_in(h: str):
    """(name, params) when the header ends in a lambda introducer, else None."""
    for m in reversed(list(_LAMBDA.finditer(h))):
        before = h[:m.start()].rstrip()
        if before and before[-1] not in "=(,{" and not before.endswith("return"):
            continue
        rest_at = m.end()
        params = []
        if m.group(1):
            p = m.start(1)
            q = close_of(h, p)
            if q < 0:
                continue
            params = _params(h, p)
            rest_at = q + 1
        rest = h[rest_at:]
        if not re.fullmatch(r"\s*(?:mutable\s*)?(?:noexcept\s*)?(?:->\s*[\w:<>*&\s,]+)?\s*", rest):
            continue
        nm = re.search(r"(\w+)\s*=\s*$", before)
        return (nm.group(1) if nm else "<lambda>"), params
    return None


def _classify(header: str, in_fn: bool, at: int) -> Scope:
    h = header.strip()
    # A macro invocation on its own line before the definition (`EB_NAMES(X)`,
    # no semicolon) is not the function's name.
    while True:
        m = re.match(r"[A-Z_][A-Z0-9_]*\s*\([^()]*\)\s*\n", h)
        if not m:
            break
        h = h[m.end():].strip()
    if in_fn:
        lam = _lambda_in(h)
        if lam:
            return Scope("lambda", lam[0], lam[1], at)
        return Scope("block", "", [], at)
    if re.search(r"\bnamespace\b", h) and "(" not in h:
        m = re.search(r"\bnamespace\s+([\w:]+)\s*$", h)
        return Scope("ns", m.group(1) if m else "", [], at)
    if re.search(r'\bextern\s*"', h):
        return Scope("ns", "", [], at)
    eq = _top_eq(h)
    p = _top_paren(h)
    if (re.search(r"\b(struct|class|union|enum)\b", h) and (p < 0 or 0 <= eq < p)
            and eq < 0):
        return Scope("class", "", [], at)
    if eq >= 0 and (p < 0 or eq < p):
        m = re.search(r"(\w+)\s*(?:\[[^\]]*\])?\s*$", h[:eq])
        return Scope("var", m.group(1) if m else "?", [], at)
    if p >= 0:
        m = _IDENT_BEFORE.search(h[:p])
        name = re.sub(r"\s+", "", m.group(1)).split("::")[-1] if m else "?"
        return Scope("fn", name, _params(h, p), at)
    m = re.search(r"(\w+)\s*(?:\[[^\]]*\]\s*)*$", h)
    return Scope("var", m.group(1) if m else "?", [], at)


def _scan_scopes(bt: str) -> list[Scope]:
    stack: list[Scope] = []
    done: list[Scope] = []
    last = 0
    skip = -1
    for i, ch in enumerate(bt):
        if i <= skip:
            continue
        if ch == "{":
            j = i + 1
            while j < len(bt) and bt[j] in " \t\n":
                j += 1
            if j < len(bt) and bt[j] == "}":
                skip = j  # `{}` (a default argument, an empty body): no scope
                continue
            in_fn = any(s.kind in ("fn", "var", "lambda") for s in stack)
            s = _classify(bt[last:i], in_fn, i)
            s.parent = stack[-1] if stack else None
            nss = [p for x in stack if x.kind == "ns" for p in x.name.split("::")
                   if p and p not in ("dauntless", "host")]
            if s.kind in ("fn", "var"):
                s.qual = "::".join(nss + [s.name])
            elif s.kind == "lambda":
                host = next((x for x in reversed(stack) if x.kind in ("fn", "var", "lambda")), None)
                s.qual = (host.qual + "::" if host else "") + s.name
            else:
                s.qual = s.name
            stack.append(s)
            last = i + 1
        elif ch == "}":
            if stack:
                s = stack.pop()
                s.close = i
                done.append(s)
            last = i + 1
        elif ch == ";":
            last = i + 1
    for s in stack:
        s.close = len(bt)
        done.append(s)
    done.sort(key=lambda s: s.open)
    return done


# ── Source ──────────────────────────────────────────────────────────────────


class Source:
    """One file's raw, stripped and comment-free text, and its scopes."""

    def __init__(self, rel: str, raw: str):
        self.rel = rel
        self.raw = raw
        self.st = strip(raw)
        self.ct = _code_text(raw, self.st)
        self.bt = _blank_pp(self.st)
        self.macros = _macro_spans(self.st)
        self.scopes = _scan_scopes(self.bt)
        self._opens = [s.open for s in self.scopes]
        self._where: dict = {}
        self.aliases = {a: b.split("::")[-1] for a, b in
                        re.findall(r"\bnamespace\s+(\w+)\s*=\s*([\w:]+)\s*;", self.st)}
        self.includes = re.findall(r'^[ \t]*#[ \t]*include[ \t]*"(?:host/)?([\w.]+)"', raw, re.M)
        self.problems: list[str] = []

    @classmethod
    def from_path(cls, path: Path) -> "Source":
        return cls(path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8"))

    def line(self, pos: int) -> int:
        return self.raw.count("\n", 0, pos) + 1

    def text(self, a: int, b: int) -> str:
        return re.sub(r"\s+", " ", self.raw[a:b]).strip()

    def chain(self, pos: int) -> list[Scope]:
        """The scopes containing `pos`, outermost first (the last scope opened
        before `pos`, then its parents that still contain it)."""
        k = bisect.bisect_left(self._opens, pos) - 1
        out = []
        s = self.scopes[k] if k >= 0 else None
        while s is not None:
            if s.open < pos <= s.close:
                out.append(s)
            s = s.parent
        out.reverse()
        return out

    def where(self, pos: int):
        """(function, innermost fn/lambda scope or None, its outer scope)."""
        w = self._where.get(pos)
        if w is None:
            w = self._where[pos] = self._where_at(pos)
        return w

    def _where_at(self, pos: int):
        for a, b, name in self.macros:
            if a <= pos < b:
                return "#define " + name, None, None
        ch = self.chain(pos)
        outer = next((s for s in ch if s.kind in ("fn", "var", "lambda")), None)
        inner = next((s for s in reversed(ch) if s.kind in ("fn", "lambda")), None)
        return (outer.qual if outer else None), inner, outer


# ── Primitives ──────────────────────────────────────────────────────────────

# name -> (kind, receiver index, name index); kind "dict" = a module dict read
# (a site only when the receiver resolves to a module).
PRIMS = {
    "PyObject_GetAttr": ("attr", 0, 1),
    "PyObject_GetAttrString": ("attr", 0, 1),
    "PyObject_GenericGetAttr": ("attr", 0, 1),
    "_PyObject_LookupAttr": ("attr", 0, 1),
    "PyObject_GetOptionalAttr": ("attr", 0, 1),
    "PyObject_GetOptionalAttrString": ("attr", 0, 1),
    "PyObject_HasAttr": ("attr", 0, 1),
    "PyObject_HasAttrString": ("attr", 0, 1),
    "PyObject_HasAttrWithError": ("attr", 0, 1),
    "PyObject_HasAttrStringWithError": ("attr", 0, 1),
    "PyObject_CallMethod": ("attr", 0, 1),
    "PyObject_CallMethodNoArgs": ("attr", 0, 1),
    "PyObject_CallMethodOneArg": ("attr", 0, 1),
    "PyObject_CallMethodObjArgs": ("attr", 0, 1),
    "PyObject_VectorcallMethod": ("attr", None, 0),
    "getattr": ("attr", 0, 1),        # py:: / pybind11::
    "hasattr": ("attr", 0, 1),
    "PyImport_ImportModule": ("import", None, 0),
    "PyImport_GetModule": ("import", None, 0),
    "PyImport_Import": ("import", None, 0),
    "PyImport_ImportModuleLevel": ("import", None, 0),
    "PyImport_ImportModuleLevelObject": ("import", None, 0),
    "import": ("import", None, 0),    # py::module_::import
    "PyDict_GetItemString": ("dict", 0, 1),
    "PyDict_GetItem": ("dict", 0, 1),
    "PyDict_GetItemWithError": ("dict", 0, 1),
    "_PyDict_GetItemStringWithError": ("dict", 0, 1),
}
_C_API = [n for n in PRIMS if n not in ("getattr", "hasattr", "import")]
_PRIM_RX = re.compile(
    r"(?<![\w.>:])(%s)\s*\(" % "|".join(sorted(_C_API, key=len, reverse=True))
    + r"|\b(?:py|pybind11)\s*::\s*(getattr|hasattr)\s*\("
    + r"|\b(?:py|pybind11)\s*::\s*module_?\s*::\s*(import)\s*\("
    + r"|(?:\.|->)\s*(attr)\s*\(")

GATE = re.compile(r"\b(resolve_fixed|resolve_remembered|call_native|is_object_class|record_of|reaches_fixed|"
                  r"condition_handle|native_call0|\w*_record|rec_of)\s*\(")


def _receiver_before(st: str, pos: int) -> tuple[int, int]:
    """The expression ending just before `pos` (a `.attr(`'s object)."""
    j = pos
    while j > 0 and st[j - 1].isspace():
        j -= 1
    end = j
    while j > 0:
        c = st[j - 1]
        if c in ")]":
            o = "(" if c == ")" else "["
            depth = 0
            k = j - 1
            while k >= 0:
                if st[k] == c:
                    depth += 1
                elif st[k] == o:
                    depth -= 1
                    if depth == 0:
                        break
                k -= 1
            j = k
            continue
        if c.isalnum() or c == "_" or c == "\"":
            j -= 1
            continue
        if c == "." or c == ":":
            j -= 1
            continue
        if c == ">" and j >= 2 and st[j - 2] == "-":
            j -= 2
            continue
        break
    return j, end


# ── The scan ────────────────────────────────────────────────────────────────


@dataclass
class _Raw:
    """A candidate site before helper resolution."""
    src: Source
    pos: int
    via: str
    kind: str
    recv: tuple | None     # (a, b) span of the receiver expression
    name: tuple | None     # (a, b) span of the name / module expression
    mod: tuple | None = None  # (a, b) span of a module-NAME argument (helper calls)
    helper: tuple | None = None


@dataclass
class Scan:
    sites: list = field(default_factory=list)
    helpers: dict = field(default_factory=dict)   # (file, name) -> H derived
    gate_ok: dict = field(default_factory=dict)   # (file, name) -> a gate before its lookup
    helper_inner: dict = field(default_factory=dict)  # (file, name) -> helpers it calls with its parameter
    problems: list = field(default_factory=list)
    primitives: int = 0


def _ternary(e: str):
    """`c ? a : b` split into [a, b] (nested on the right), else None."""
    depth = 0
    q = -1
    for i, ch in enumerate(e):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == '"':
            continue
        elif depth == 0 and ch == "?" and q < 0:
            q = i
        elif depth == 0 and ch == ":" and q >= 0 and e[i - 1:i] != ":" and e[i + 1:i + 2] != ":":
            rest = _ternary(e[i + 1:])
            return [e[q + 1:i]] + (rest if rest is not None else [e[i + 1:]])
    return None


def _strip_expr(e: str) -> str:
    e = e.strip()
    while True:
        new = re.sub(r"\s*(?:\.|->)\s*(?:get|ptr|release)\s*\(\s*\)$", "", e)
        new = re.sub(r"^[&*]\s*", "", new).strip()
        if new.startswith("(") and close_of(new, 0) == len(new) - 1:
            new = new[1:-1].strip()
        if new == e:
            return e
        e = new


_AFTER_ASSIGN = re.compile(r'\s*=(?!=)\s*(?:[\w:]+\s*[(<][^;"]{0,60}?)?"([^"\\]*)"')
_AFTER_CTOR = re.compile(r'\s*[({]\s*(?:[\w:]+\s*\(\s*){0,2}"([^"\\]*)"')
_AFTER_ROW = re.compile(r'\s*,\s*"([^"\\]*)"\s*[)}]')
# A names row: `{&n.x, "X"}`, or an interner filling a slot by name:
# `intern(n.x, "X")`, `interned(x, "X")`, `name_of(x, "X")`, an X-macro row
# `X(n_x, "X")` (any callee when the slot is passed by address).
_BEFORE_ROW = re.compile(r'(?:\{|\b(?:\w*intern\w*|name_of|X)\s*\()\s*&?\s*'
                         r'(?:\w+\s*(?:\.|->)\s*)*$|\(\s*&\s*(?:\w+\s*(?:\.|->)\s*)*$')


def _occurrences(text: str, T: str, a: int, b: int):
    """Every word-bounded occurrence of T in text[a:b]."""
    n = len(T)
    i = text.find(T, a, b)
    while i >= 0:
        if ((i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_"))
                and (i + n >= len(text) or not (text[i + n].isalnum() or text[i + n] == "_"))):
            yield i
        i = text.find(T, i + n, b)


def _binding_values(text: str, T: str, a: int, b: int, member: bool | None = None) -> set:
    """The literals T is bound to in text[a:b]: `T = ...("X")` / `T = "X"`,
    `Ref T(...("X"))` / `py::str T("X")`, a row `intern(n.T, "X")` /
    `{&n.T, "X"}`."""
    vals = set()
    n = len(T)
    for i in _occurrences(text, T, a, b):
        prev = text[i - 1] if i > 0 else ""
        k = i - 1
        while k >= 0 and text[k] in " \t\n":
            k -= 1
        is_member = k >= 0 and (text[k] == "." or text[k - 1:k + 1] == "->")
        if member is not None and is_member != member:
            continue  # `n.name` is bound by `n.name = ...` / `{&n.name, "X"}` only
        m = _AFTER_ASSIGN.match(text, i + n)
        if m:
            vals.add(m.group(1))
            continue
        if prev not in (".", ">", ":"):
            m = _AFTER_CTOR.match(text, i + n)
            if m:
                vals.add(m.group(1))
                continue
        m = _AFTER_ROW.match(text, i + n)
        if m and _BEFORE_ROW.search(text, max(0, i - 80), i):
            vals.add(m.group(1))
    return vals


class _Resolver:
    def __init__(self, src: Source):
        self.src = src
        self._rx: dict = {}
        self._cache: dict = {}

    def _bindings(self, T: str, a: int, b: int, member=None) -> set:
        got = self._cache.get((T, a, b, member))
        if got is None:
            got = self._cache[(T, a, b, member)] = frozenset(
                _binding_values(self.src.ct, T, a, b, member))
        return set(got)

    def literal(self, expr_span, pos) -> str | None:
        """The one name `expr` resolves to, else None."""
        v = self.names(expr_span, pos)
        return v[0] if v is not None and len(v) == 1 else None

    def names(self, expr_span, pos) -> list | None:
        """Every name `expr` may be (a ternary or an array of names is
        several), else None (UNRESOLVED)."""
        a, b = expr_span
        return self._names(self.src.ct[a:b], pos, 0)

    def _names(self, e: str, pos: int, depth: int):
        if depth > 4:
            return None
        e = _strip_expr(e)
        m = re.fullmatch(r'"([^"\\]*)"', e)
        if m:
            return [m.group(1)]
        parts = _ternary(e)
        if parts is not None:
            out = []
            for x in parts:
                v = self._names(x, pos, depth + 1)
                if v is None:
                    return None
                out += [n for n in v if n not in out]
            return out
        # An interner call: f("X"), or a slot-and-literal one: interned(slot, "X").
        m = re.fullmatch(r'(?:\w+\s*::\s*)*\w+\s*\((?:[^()"]*,)?\s*"([^"\\]*)"\s*\)', e)
        if m:
            return [m.group(1)]
        m = re.fullmatch(r"(?:\w+\s*(?:\(\s*\))?\s*(?:\.|->|::)\s*)*(\w+)\s*(\(\s*\))?"
                         r"\s*(\[[^\]]*\])?", e)
        if not m or e.isdigit():
            return None
        T = m.group(1)
        _fn, _inner, outer = self.src.where(pos)
        if m.group(3):
            return self._array(T, pos, depth, outer)
        member = bool(re.search(r"(?:\.|->)\s*%s\s*(?:\(\s*\))?$" % re.escape(T), e))
        base = re.match(r"(\w+)\s*(?:\.|->)\s*\w+$", e)
        if member and base and outer is not None:
            # `x.name` with x a range-for variable over a table of rows.
            v = self._range_for(base.group(1), outer, pos)
            if v is not None:
                return v
        if m.group(2) and not member:
            v = self._returned(T)
            if v is not None:
                return [v]
        if outer is not None:
            v = self._bindings(T, outer.open, outer.close, member)
            if v:
                return [v.pop()] if len(v) == 1 else None
            if not member:
                v = self._local_rhs(T, outer, pos, depth)
                if v is not None:
                    return v
                v = self._range_for(T, outer, pos)
                if v is not None:
                    return v
        if member:
            v = self._bindings(T, 0, len(self.src.ct), member)
            if not v:
                v = self._positional(T, pos, depth)
        elif outer is not None and self._declared_in(T, outer):
            return None  # a local the function never binds to a name
        else:
            v = self._file_scope_bindings(T)
        return [v.pop()] if len(v) == 1 else None

    def _file_scope_bindings(self, T) -> set:
        """A bare name declared at file scope (a global, a file constant) is
        bound anywhere in the file (`g_x = intern("X")` in install); a name
        with no file-scope declaration is some function's local, never
        resolved from another function."""
        got = self._cache.get((T, "file"))
        if got is None:
            occ = list(_occurrences(self.src.ct, T, 0, len(self.src.ct)))
            glob = any(self.src.where(i)[2] is None for i in occ)
            vals = _binding_values(self.src.ct, T, 0, len(self.src.ct), False) if glob else set()
            got = self._cache[(T, "file")] = frozenset(vals)
        return set(got)

    _NOT_TYPES = {"return", "case", "else", "delete", "throw", "sizeof", "new", "goto", "co_return"}

    def _declared_in(self, T, scope) -> bool:
        """T is declared in the function (a local or a parameter), so it
        shadows any file-scope name."""
        st = self.src.st
        rx = re.compile(r"(?<![\w.>])([A-Za-z_][\w:]*(?:<[^;{}()]*>)?)\s*[*&]*\s+[*&]*\s*%s"
                        r"\s*(?:=(?!=)|;|\(|\{|\[|,|\)|:)" % re.escape(T))
        for m in rx.finditer(st, scope.open - 400 if scope.open >= 400 else 0, scope.close):
            if m.group(1) not in self._NOT_TYPES:
                return True
        return False

    def _returned(self, f) -> str | None:
        """`f()`, a function of this file that returns one interned name."""
        for s in self.src.scopes:
            if s.kind == "fn" and s.name == f:
                lits = set(re.findall(r'\b(?:\w*[Ii]ntern\w*|name_of|name)\s*\((?:[^()"]*,)?\s*'
                                      r'"([^"\\]*)"\s*\)', self.src.ct[s.open:s.close]))
                return lits.pop() if len(lits) == 1 else None
        return None

    def _range_for(self, T, outer, pos):
        """`for (auto [x, T] : {{..., "A"}, {..., "B"}})`: every element's one
        literal."""
        st, ct = self.src.st, self.src.ct
        for m in re.finditer(r"\bfor\s*\(", st[outer.open:min(pos, outer.close)]):
            i = outer.open + m.end() - 1
            j = close_of(st, i)
            if j < 0 or j > pos:
                continue
            head = st[i + 1:j]
            c = re.search(r"(?<!:):(?!:)\s*(?:[\w:<>, *]*)?\{", head)
            if c is None:
                # `for (const Row& x : rows)`: the named table's initialiser.
                c2 = re.search(r"(?<!:):(?!:)\s*(\w+)\s*$", head)
                if not c2 or not re.search(r"\b%s\b" % re.escape(T), head[:c2.start()]):
                    continue
                am = re.compile(r"(?<![\w.>])%s\s*(?:\[[^\]]*\])+\s*=?\s*\{" %
                                re.escape(c2.group(1))).search(st, outer.open, i)
                if am is None:
                    am = re.compile(r"(?<![\w.>])%s\s*(?:\[[^\]]*\])+\s*=?\s*\{" %
                                    re.escape(c2.group(1))).search(st, 0, i)
                if am is None:
                    return None
                a = am.end() - 1
            else:
                if not re.search(r"\b%s\b" % re.escape(T), head[:c.start()]):
                    continue
                a = i + 1 + c.end() - 1
            b = close_of(st, a)
            out = []
            for x, y in split_top(st, a + 1, b):
                lits = re.findall(r'"([^"\\]*)"', ct[x:y])
                if len(lits) != 1:
                    return None
                out.append(lits[0])
            return out or None
        return None

    def _local_rhs(self, T, outer, pos, depth):
        """A local `T = <expr>;` / `Ref T(<expr>)` of the function, its
        expression resolved (every assignment must agree)."""
        st, ct = self.src.st, self.src.ct
        out = None
        for i in _occurrences(st, T, outer.open, min(pos, outer.close)):
            if i > 0 and st[i - 1] in ".>":
                continue
            m = re.compile(r"\s*(=(?!=)|\()").match(st, i + len(T))
            if not m:
                continue
            k = m.end() - 1
            if st[k] == "(":
                if not re.search(r"[\w>*&]\s+$|[*&]\s*$", st[max(0, i - 40):i]):
                    continue  # a call T(...), not a declaration
                end = close_of(st, k)
                a, b = k + 1, end
            else:
                b = k + 1
                depth_ = 0
                while b < len(st) and not (st[b] in ";," and depth_ == 0):
                    if st[b] in "([{":
                        depth_ += 1
                    elif st[b] in ")]}":
                        if depth_ == 0:
                            break
                        depth_ -= 1
                    b += 1
                a = k + 1
            if b <= a:
                continue
            v = self._names(ct[a:b], pos, depth + 1)
            if v is None:
                return None
            if out is not None and out != v:
                return None
            out = v
        return out

    def _positional(self, T, pos, depth) -> set:
        """A member of a struct of names filled by position: its field index
        in `struct S {...}` and the same element of an `S{...}` aggregate
        (or of a literal array beside a `{&n.a, &n.b, ...}` slot array)."""
        st, ct = self.src.st, self.src.ct
        vals = set()
        for sm in re.finditer(r"\bstruct\s+(\w+)\s*\{", st):
            i = sm.end() - 1
            j = close_of(st, i)
            if j < 0:
                continue
            fields = []
            for decl in st[i + 1:j].split(";"):
                decl = decl.strip()
                if not decl or "(" in decl:
                    continue
                for d in split_top(decl, 0, len(decl)):
                    fm = re.search(r"(\w+)\s*(?:=[^,]*)?$", decl[d[0]:d[1]])
                    if fm:
                        fields.append(fm.group(1))
            if T not in fields:
                continue
            k = fields.index(T)
            S = sm.group(1)
            for am in re.finditer(r"(?<![\w.>])%s\s*(?:\w+\s*)?=?\s*\{" % re.escape(S), st):
                p = am.end() - 1
                if p <= j:
                    continue
                q = close_of(st, p)
                elems = split_top(st, p + 1, q) if q > 0 else []
                if len(elems) == len(fields):
                    v = self._names(ct[elems[k][0]:elems[k][1]], pos, depth + 1)
                    if v and len(v) == 1:
                        vals.add(v[0])
        if vals:
            return vals
        # {&n.x, &n.y, ...} beside {"x", "y", ...} of the same length.
        for sm in re.finditer(r"\{([^{}]*&\s*\w+\s*(?:\.|->)\s*%s\b[^{}]*)\}" % re.escape(T), st):
            slots = [x.strip() for x in sm.group(1).split(",") if x.strip()]
            idx = next((i for i, x in enumerate(slots)
                        if re.fullmatch(r"&\s*\w+\s*(?:\.|->)\s*%s" % re.escape(T), x)), None)
            if idx is None:
                continue
            fn_scope = self.src.where(sm.start())[2]
            a, b = (fn_scope.open, fn_scope.close) if fn_scope else (0, len(ct))
            for lm in re.finditer(r"\{((?:\s*\"[^\"]*\"\s*,?)+)\}", ct[a:b]):
                lits = re.findall(r'"([^"]*)"', lm.group(1))
                if len(lits) == len(slots):
                    vals.add(lits[idx])
        return vals

    def _array(self, T, pos, depth, outer):
        """`T[i]`: every name of T's braced initialiser (each element
        resolved), searched in the function, then the file."""
        rx = re.compile(r"(?<![\w.>])%s\s*(?:\[[^\]]*\])+\s*=?\s*\{" % re.escape(T))
        ct = self.src.ct
        for a, b in ([(outer.open, outer.close)] if outer is not None else []) + [(0, len(ct))]:
            m = rx.search(ct, a, b)
            if not m:
                continue
            i = m.end() - 1
            j = close_of(self.src.st, i)
            if j < 0:
                return None
            out = []
            for x, y in split_top(self.src.st, i + 1, j):
                v = self._names(ct[x:y], pos, depth + 1)
                if v is None:
                    return None
                out += [n for n in v if n not in out]
            return out or None
        return None

    def param_index(self, expr_span, pos) -> int | None:
        """The innermost scope's parameter index `expr` is (or is made from
        in one step, `PyObject* n = name(mod)`), else None."""
        _fn, inner, _outer = self.src.where(pos)
        if inner is None or not inner.params:
            return None
        e = _strip_expr(self.src.st[expr_span[0]:expr_span[1]])
        if not re.fullmatch(r"\w+", e):
            return None
        if e in inner.params:
            return inner.params.index(e)
        body = self.src.st[inner.open:pos]
        for m in re.finditer(r"(?<![\w.>])%s\s*(?:=(?!=)|\(|\{)" % re.escape(e), body):
            k = inner.open + m.end() - 1
            if self.src.st[k] in "({":
                end = close_of(self.src.st, k)
            else:
                end = self.src.st.find(";", k)
            rhs = self.src.st[k + 1:end if end > 0 else k + 1].strip()
            if self.src.st[k] == "=":
                # `x = f(p)` / `x = p`: one call deep.
                c = re.fullmatch(r"(?:[\w:]+\s*(?:<[^<>]*>)?\s*\((.*)\))?(.*)", rhs, re.S)
                rhs = (c.group(1) if c.group(1) is not None else c.group(2)).strip()
            else:
                c = re.fullmatch(r"[\w:]+\s*(?:<[^<>]*>)?\s*\((.*)\)", rhs, re.S)
                rhs = c.group(1).strip() if c else rhs
            # The converter's ONE argument is the parameter (or a member of it):
            # `Ref nm(PyUnicode_InternFromString(name))`, `n = name(mod)`,
            # `attr = Py_NewRef(s.attr)`; never `PyObject_GetAttr(self, x)`.
            for i, p in enumerate(inner.params):
                if p and re.fullmatch(r"%s(?:\s*(?:\.|->)\s*\w+)*" % re.escape(p), rhs):
                    return i
        return None


_BIND_OPEN = re.compile(r"\s*(=(?!=)|\(|\{)")
_GLOBAL_ASSIGN = re.compile(r"\s*=(?!=)\s*([^;]*)")


def _sig(d) -> H:
    names = tuple(sorted(d["names"]))
    return H(d["obj"], d["mod"], names[0] if len(names) == 1 else (names or None))


class _Scanner:
    def __init__(self, sources):
        self.sources = list(sources)
        self.by_rel = {s.rel: s for s in self.sources}
        self.res = {s.rel: _Resolver(s) for s in self.sources}
        self._globals: dict = {}
        self._mod_cache: dict = {}
        self.out = Scan()

    # -- primitives
    def primitives(self, src: Source) -> list[_Raw]:
        out = []
        for m in _PRIM_RX.finditer(src.st):
            name = next(g for g in m.groups() if g)
            i = m.end() - 1
            j = close_of(src.st, i)
            if j < 0:
                src.problems.append("%s:%d %s( with no closing parenthesis" % (
                    src.rel, src.line(m.start()), name))
                continue
            args = split_top(src.st, i + 1, j)
            if name == "attr":
                if len(args) != 1:
                    continue  # not pybind's .attr(name)
                if re.match(r"\s*=(?!=)", src.st[j + 1:j + 4]):
                    continue  # `x.attr("n") = v`: a write, not a lookup
                recv = _receiver_before(src.st, m.start())
                out.append(_Raw(src, m.start(), ".attr", "attr", recv, args[0]))
                continue
            kind, ri, ni = PRIMS[name]
            if len(args) <= max(x for x in (ri, ni) if x is not None):
                src.problems.append("%s:%d %s: %d argument(s): the guard cannot read it" % (
                    src.rel, src.line(m.start()), name, len(args)))
                continue
            via = {"import": "py::module_::import", "getattr": "py::getattr",
                   "hasattr": "py::hasattr"}.get(name, name)
            recv = args[ri] if ri is not None else None
            if name == "PyObject_VectorcallMethod":
                recv = None
            out.append(_Raw(src, m.start(), via, kind, recv, args[ni]))
        return out

    # -- receivers
    def module_of(self, src: Source, span, pos, depth=0):
        """("lit", module) | ("param", index) | None for a receiver expression."""
        if span is None or depth > 4:
            return None
        key = (src.rel, span[0], span[1], src.where(pos)[1] and src.where(pos)[1].open)
        if key in self._mod_cache:
            return self._mod_cache[key]
        self._mod_cache[key] = None
        r = self._module_of(src, span, pos, depth)
        self._mod_cache[key] = r
        return r

    def _module_of(self, src: Source, span, pos, depth):
        a, b = span
        e = _strip_expr(src.st[a:b])
        off = a + src.st[a:b].find(e[:1]) if e else a
        m = re.fullmatch(r"(?:[\w]+\s*::\s*)*(\w+)\s*\((.*)\)", e, re.S)
        if m:
            fname = m.group(1)
            p = off + e.index("(")
            q = close_of(src.st, p)
            args = split_top(src.st, p + 1, q) if q > 0 else []
            if fname == "PyModule_GetDict" and args:
                return self.module_of(src, args[0], pos, depth + 1)
            if fname in ("PyImport_ImportModule", "PyImport_GetModule", "PyImport_Import",
                         "import") and args:
                return self._modname(src, args[0], pos)
            h = self.helper_for(src, fname, pos, qualified=None)
            if h is not None and h[1].mod is not None and h[1].name is None and args:
                if len(args) > h[1].mod:
                    return self._modname(src, args[h[1].mod], pos)
            return None
        m = re.fullmatch(r"(\w+)", e)
        if not m:
            return None
        V = m.group(1)
        _fn, inner, outer = src.where(pos)
        if outer is not None:
            for i in _occurrences(src.st, V, outer.open, outer.close):
                if i > 0 and src.st[i - 1] in ".>":
                    continue
                if src.where(i)[1] is not inner:
                    continue  # a binding of another (nested) function's own name
                mm = _BIND_OPEN.match(src.st, i + len(V))
                if mm is None:
                    continue
                r = self._bound(src, mm.end() - 1, pos, depth)
                if r is not None:
                    return r
        key = (src.rel, V)
        if key not in self._globals:
            self._globals[key] = None
            for i in _occurrences(src.st, V, 0, len(src.st)):
                if i > 0 and src.st[i - 1] in ".>":
                    continue
                if src.where(i)[2] is not None and not re.match(r"g_|s_|k[A-Z]", V):
                    continue  # another function's local, not a global
                mm = _GLOBAL_ASSIGN.match(src.st, i + len(V))
                if mm and re.search(r"Import|import|module|globals_of", mm.group(1)):
                    r = self._bound(src, mm.start(1) - 1, mm.start(1), depth)
                    if r is not None and r[0] == "lit":
                        self._globals[key] = r
                        break
        return self._globals[key]

    def _bound(self, src, k, pos, depth):
        """The module a binding's initialiser at src.st[k] ('=', '(' or '{') names."""
        if src.st[k] in "({":
            end = close_of(src.st, k)
            sub = split_top(src.st, k + 1, end) if end > 0 else []
            if len(sub) != 1:
                return None
            return self.module_of(src, sub[0], pos, depth + 1)
        end = src.st.find(";", k)
        if end < 0:
            return None
        return self.module_of(src, (k + 1, end), pos, depth + 1)

    def _modname(self, src, span, pos):
        p = self.res[src.rel].param_index(span, pos)
        if p is not None:
            return ("param", p)
        v = self.res[src.rel].literal(span, pos)
        return ("lit", v) if v is not None else None

    # -- helpers
    def visible(self, src: Source) -> list[Source]:
        seen, todo = [], [src.rel]
        while todo:
            r = todo.pop()
            if r in seen or r not in self.by_rel:
                continue
            seen.append(r)
            for inc in self.by_rel[r].includes:
                rel = r.rsplit("/", 1)[0] + "/" + inc if "/" in r else inc
                todo.append(rel)
        return [self.by_rel[r] for r in seen]

    def helper_for(self, src: Source, fname: str, pos: int, qualified):
        """The helper `fname` names at `pos` in `src`, as (key, H, scope), or
        None. Unqualified: a named lambda of the same function, else the
        nearest preceding function of that name in the file, else one of a
        header the file includes. Qualified (`callout::mod_attr`,
        `mt::call_native`, aliases resolved): a helper whose qualified name
        ends so, in the file, an included header or the .cc behind one."""
        cands = self._helpers.get(fname, [])
        if not cands:
            return None
        _fn, _inner, outer = src.where(pos)
        q = (qualified or "").replace(" ", "").rstrip(":")
        vis = [s.rel for s in self.visible(src)]
        if q:
            parts = q.split("::")
            parts[0] = src.aliases.get(parts[0], parts[0])
            want = "::".join(p for p in parts if p not in ("dauntless", "host", "")) + "::" + fname
            want = want.lstrip(":")
            partners = {v[:-2] + ".cc" for v in vis if v.endswith(".h")}
            ok = [c for c in cands if c[2].kind == "fn" and
                  (c[0][1] == want or c[0][1].endswith("::" + want))
                  and (c[0][0] in vis or c[0][0] in partners)]
            return ok[0] if len(ok) == 1 else (self._nearest(ok, src, pos) if ok else None)
        local = [c for c in cands if c[0][0] == src.rel]
        for c in local:
            if c[2].kind != "lambda":
                continue
            o = c[2]
            while o.parent is not None and o.parent.kind not in ("ns", "class"):
                o = o.parent
            if outer is not None and o.open == outer.open and c[2].open < pos:
                return c
        fns = [c for c in local if c[2].kind == "fn"]
        if fns:
            return self._nearest(fns, src, pos)
        for c in cands:
            if c[0][0] in vis and c[0][0].endswith(".h") and c[2].kind == "fn":
                return c
        # A function of another file in the caller's own namespace (declared
        # in a shared header: getters_internal.h's attr_of).
        if outer is not None and "::" in outer.qual:
            ns = outer.qual.rsplit("::", 1)[0]
            same = [c for c in cands if c[2].kind == "fn" and "::" in c[0][1]
                    and c[0][1].rsplit("::", 1)[0] == ns]
            if len(same) == 1:
                return same[0]
        return None

    @staticmethod
    def _nearest(cands, src, pos):
        same = [c for c in cands if c[0][0] == src.rel]
        before = [c for c in same if c[2].open < pos]
        if before:
            return max(before, key=lambda c: c[2].open)
        return min(same or cands, key=lambda c: c[2].open)

    def run(self) -> Scan:
        raws = {s.rel: self.primitives(s) for s in self.sources}
        self.out.primitives = sum(len(r) for r in raws.values())
        self._helpers: dict[str, list] = {}
        derived: dict[tuple, dict] = {}   # (file, qual, scope open) -> signature
        conflicts = set()
        # Fixed point: a helper found makes its callers' rows sites, which may
        # make their enclosing function a helper.
        calls: dict[str, list[_Raw]] = {s.rel: [] for s in self.sources}
        for _round in range(10):
            changed = False
            for src in self.sources:
                for r in raws[src.rel] + calls[src.rel]:
                    key, sig = self._derive(src, r)
                    if key is None:
                        continue
                    scope = sig.pop("scope")
                    d = derived.setdefault(key + (scope.open,), {
                        "obj": None, "mod": None, "names": set(), "scope": scope,
                        "first": r.pos, "inner": set()})
                    for k, v in sig.items():
                        if v is None:
                            continue
                        if k == "name":
                            if v not in d["names"]:
                                d["names"].add(v)
                                changed = True
                            continue
                        if d[k] is None:
                            d[k] = v
                            changed = True
                        elif d[k] != v and k != "obj":
                            conflicts.add("%s %s(): passes its parameters %d and %d as the "
                                          "same %s: the guard cannot read it" % (
                                              key[0], key[1], d[k], v, k))
                    d["first"] = min(d["first"], r.pos)
                    d["inner"].add(r.helper)
            self._helpers = {}
            self._mod_cache = {}  # a receiver's module may come from a helper found this round
            self._globals = {}
            for key, d in derived.items():
                self._helpers.setdefault(key[1].split("::")[-1], []).append(
                    (key[:2], _sig(d), d["scope"]))
            new_calls = {s.rel: self.helper_calls(s) for s in self.sources}
            if sum(map(len, new_calls.values())) != sum(map(len, calls.values())):
                changed = True
            calls = new_calls
            if not changed:
                break
        for key, d in derived.items():
            k2 = key[:2]
            h = _sig(d)
            if k2 in self.out.helpers and (self.out.helpers[k2].mod, self.out.helpers[k2].name) \
                    != (h.mod, h.name):
                conflicts.add("%s %s(): two helpers of this name with different signatures "
                              "(%s, %s): rename one" % (k2[0], k2[1], self.out.helpers[k2], h))
            self.out.helpers.setdefault(k2, h)
            src = self.by_rel[key[0]]
            ok = bool(GATE.search(src.st, d["scope"].open, d["first"]))
            self.out.gate_ok[k2] = self.out.gate_ok.get(k2, True) and ok
            self.out.helper_inner.setdefault(k2, set()).update(d["inner"])
        for src in self.sources:
            for r in raws[src.rel] + calls[src.rel]:
                self.out.sites.extend(self.site(src, r))
            self.out.problems.extend(dict.fromkeys(src.problems))
        self.out.problems.extend(sorted(conflicts))
        self.out.sites.sort(key=lambda s: (s.path, s.pos))
        return self.out

    def _derive(self, src, r: _Raw):
        """((file, scope name), signature) when r's name / module / receiver is
        the innermost scope's parameter, else (None, None)."""
        _fn, inner, _outer = src.where(r.pos)
        if inner is None or inner.name == "<lambda>":
            return None, None
        res = self.res[src.rel]
        sig = {"obj": None, "mod": None, "name": None, "scope": inner}
        hit = False
        if r.name is not None:
            p = res.param_index(r.name, r.pos)
            if p is not None:
                sig["mod" if r.kind == "import" else "name"] = p
                hit = True
        if r.mod is not None:
            p = res.param_index(r.mod, r.pos)
            if p is not None:
                sig["mod"] = p
                hit = True
        if r.recv is not None and r.kind != "import":
            mo = self.module_of(src, r.recv, r.pos)
            if mo is not None and mo[0] == "param":
                sig["mod"] = mo[1]
                hit = True
            elif mo is None and hit:
                p = res.param_index(r.recv, r.pos)
                if p is not None:
                    sig["obj"] = p
        if not hit:
            return None, None
        if r.kind == "dict" and sig["mod"] is None:
            return None, None
        return (src.rel, inner.qual), sig

    def helper_calls(self, src: Source) -> list[_Raw]:
        out = []
        names = [n for n in self._helpers]
        if not names:
            return out
        rx = re.compile(r"(?<![\w.>])((?:\w+\s*::\s*)*)(%s)\s*\(" %
                        "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)))
        for m in rx.finditer(src.st):
            q = m.group(1).replace(" ", "")
            if q.split("::")[0] in ("std", "py", "pybind11"):
                continue
            fn, _inner, outer = src.where(m.start())
            if fn is None:
                continue  # a definition or a declaration
            h = self.helper_for(src, m.group(2), m.start(), q)
            if h is None:
                continue
            key, sig, scope = h
            if scope.kind == "fn" and src.rel == key[0] and _is_header_of(src, scope, m.start()):
                continue
            i = m.end() - 1
            j = close_of(src.st, i)
            if j < 0:
                continue
            args = split_top(src.st, i + 1, j)
            need = max(x for x in (sig.obj, sig.mod) + sig.names if x is not None)
            if len(args) <= need:
                src.problems.append("%s:%d %s(): %d argument(s), the helper's signature %s "
                                    "needs %d" % (src.rel, src.line(m.start()), m.group(2),
                                                  len(args), sig, need + 1))
                continue
            recv = args[sig.obj] if sig.obj is not None else None
            if not sig.names:
                out.append(_Raw(src, m.start(), m.group(2), "import", None, args[sig.mod],
                                None, key))
            for ni in sig.names:
                mod = args[sig.mod] if sig.mod is not None else None
                out.append(_Raw(src, m.start(), m.group(2), "attr", recv, args[ni], mod, key))
        return out

    def site(self, src: Source, r: _Raw) -> list:
        fn, inner, _outer = src.where(r.pos)
        res = self.res[src.rel]
        param = False
        key, _sig = self._derive(src, r)
        if key is not None:
            param = True
        module = None
        if r.mod is not None:
            v = res.literal(r.mod, r.pos)
            module = v
        elif r.recv is not None and r.kind != "import":
            mo = self.module_of(src, r.recv, r.pos)
            if mo is not None and mo[0] == "lit":
                module = mo[1]
        if r.kind == "dict":
            if module is None:
                return []  # a dict read, not a module's
            kind = "attr"
        else:
            kind = r.kind
        names = res.names(r.name, r.pos) if (r.name is not None and not param) else None
        out = []
        for name in (names or [None]):
            m = name if kind == "import" else module
            out.append(Site(src.rel, src.line(r.pos), fn or "<file>",
                            inner.qual if inner else (fn or "<file>"), r.via, kind, m, name,
                            src.text(*r.name) if r.name else "", param, r.helper, r.pos))
        return out


def _is_header_of(src: Source, scope: Scope, pos: int) -> bool:
    return pos < scope.open and src.st.rfind(";", 0, scope.open) < pos


def scan(sources) -> Scan:
    return _Scanner(sources).run()


def sources() -> list[Source]:
    files = sorted(list(HOST.glob("*.cc")) + list(HOST.glob("*.h")) + list(HOST.glob("*.inc")))
    return [Source.from_path(p) for p in files]


def method_names() -> set:
    """Every METHOD row's name in methods/*.def (the C App methods)."""
    out = set()
    for p in sorted((HOST / "methods").glob("*.def")):
        st = strip(p.read_text(encoding="utf-8"))
        out.update(m.group(1) for m in
                   re.finditer(r"^METHOD\(\s*\w+\s*,\s*(\w+)\s*,", st, re.M))
    return out


def honour_list() -> dict:
    """method_table.h's honour list: file -> the method names its line names."""
    text = (HOST / "method_table.h").read_text(encoding="utf-8")
    start = text.index("These existing native readers still honour")
    out: dict = {}
    current = None
    for ln in text[start:].splitlines()[1:]:
        if not ln.startswith("//"):
            break
        body = ln[2:]
        if body.startswith(" ("):
            break  # the "(Ruling ... removed ...)" paragraphs after the list
        m = re.match(r"\s+(\w+\.(?:cc|h))\s+(.*)", body)
        if m:
            current = m.group(1)
            body = m.group(2)
        if current is None:
            continue
        out.setdefault(current, set()).update(re.findall(r"\b([A-Z][a-z]\w*)\b", body))
    return out
