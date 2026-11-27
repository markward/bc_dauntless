"""The machinery the Stage 5b frozen oracles share (tests/helpers/
start_firing_oracle.py, tests/helpers/fire_glue_oracle.py): build a frozen
body from its text, bind it onto its live owner for a ``with`` block, put
back exactly what was there, and compare a body's AST with the live one
(its statements: docstrings are left out of the comparison, Ruling CPA-60).

Shared HARNESS machinery: it holds no frozen body, so it is outside the
oracles' EVOLUTION RULE and may change like any test helper (as long as
the oracle tests stay green). A TEST helper, not engine code. Our design throughout (none of it is
SDK-forced): the oracle bodies are kept as text in the oracle modules and
recompiled per install, so a mutation (a textual edit) can be applied and
the names a body reads are the live owner module's, looked up at call time.
"""
from __future__ import annotations

import __future__
import ast
import contextlib
import dataclasses
import importlib
import inspect
import textwrap
import types
from typing import Callable, Optional

MISSING = object()

_FUTURE = __future__.annotations.compiler_flag


@dataclasses.dataclass(frozen=True)
class Entry:
    """One frozen body: its key, where it is bound live (`module`, and
    `cls` in it or None for the module itself, attribute `attr`), the oracle
    module's object holding its text (`source`), and the globals it runs on
    (`globals`, default the live owner module's ``__dict__``)."""
    key: str
    module: str
    cls: Optional[str]
    attr: str
    source: Callable[[], object]
    globals: Optional[Callable[[], dict]] = None
    filename: Optional[Callable[[], str]] = None

    def owner_module(self):
        return importlib.import_module(self.module)

    def owner(self):
        mod = self.owner_module()
        return mod if self.cls is None else getattr(mod, self.cls)

    def run_globals(self) -> dict:
        if self.globals is not None:
            return self.globals()
        return self.owner_module().__dict__


def source_text(obj) -> str:
    """`obj`'s text, dedented (a contextmanager is read through its
    ``__wrapped__``: the decorator line is part of the text)."""
    return textwrap.dedent(inspect.getsource(inspect.unwrap(obj)))


def edited(key: str, src: str, edits) -> str:
    """`src` with the textual `edits` [(old, new)] applied. Each `old` must
    occur exactly once in the body (PF12)."""
    for old, new in edits:
        n = src.count(old)
        assert n, "mutation %r: %r not in the body" % (key, old)
        assert n == 1, "mutation %r: %r not unique in the body" % (key, old)
        src = src.replace(old, new)
    return src


def compile_function(src: str, g: dict, *, cls=None, filename: str,
                     qualname: Optional[str] = None):
    """The function `src` (one ``def``, decorators allowed) defined with
    globals `g`. With `cls`, it is compiled as a method of a holder class
    and its zero-arg ``super()`` gets a fresh ``__class__`` cell holding the
    REAL class `cls` (``types.CellType(cls)``). Its defaults are evaluated
    against a copy of `g`, so nothing lands in the live module; its
    decorators are applied after it is bound to `g`, evaluated in `g`."""
    if cls is not None:
        src = "class __oracle_holder__:\n" + textwrap.indent(src, "    ")
    tree = ast.parse(src)
    fdef = tree.body[0].body[0] if cls is not None else tree.body[0]
    assert isinstance(fdef, ast.FunctionDef), type(fdef)
    decorators = fdef.decorator_list
    fdef.decorator_list = []
    code = compile(tree, filename, "exec", flags=_FUTURE, dont_inherit=True)
    ns = dict(g)
    exec(code, ns)
    made = (ns["__oracle_holder__"].__dict__[fdef.name] if cls is not None
            else ns[fdef.name])
    closure = None
    free = made.__code__.co_freevars
    if free:
        assert free == ("__class__",) and cls is not None, free
        closure = (types.CellType(cls),)
    fn = types.FunctionType(made.__code__, g, made.__name__,
                            made.__defaults__, closure)
    fn.__kwdefaults__ = made.__kwdefaults__
    fn.__annotations__ = dict(made.__annotations__)
    fn.__doc__ = made.__doc__
    fn.__module__ = dict.get(g, "__name__")
    fn.__qualname__ = qualname or fdef.name
    for dec in reversed(decorators):
        expr = ast.Expression(body=dec)
        fn = eval(compile(expr, filename, "eval"), g)(fn)
    return fn


def build(entry: Entry, edits=None):
    """`entry`'s body, (textually edited by `edits`,) ready to bind."""
    src = source_text(entry.source())
    if edits:
        src = edited(entry.key, src, edits)
    filename = (entry.filename() if entry.filename is not None
                else "<frozen %s>" % entry.key)
    owner = entry.owner()
    return compile_function(
        src, entry.run_globals(), filename=filename,
        cls=owner if entry.cls is not None else None,
        qualname=("%s.%s" % (entry.cls, entry.attr) if entry.cls
                  else entry.attr))


def current(owner, attr):
    """What `owner`'s own namespace binds to `attr` now (MISSING if none)."""
    return vars(owner).get(attr, MISSING)


class Binder:
    """setattr with a record; ``restore()`` puts back exactly what was
    there (deleting what was absent), newest first."""

    def __init__(self):
        self.saved = []

    def bind(self, owner, attr, value):
        self.saved.append((owner, attr, current(owner, attr)))
        setattr(owner, attr, value)

    def restore(self):
        while self.saved:
            owner, attr, old = self.saved.pop()
            if old is MISSING:
                if attr in vars(owner):
                    delattr(owner, attr)
            else:
                setattr(owner, attr, old)


def check_mutations(entries, mutations):
    unknown = set(mutations or {}) - {e.key for e in entries}
    assert not unknown, "no such oracle key: %r" % sorted(unknown)


@contextlib.contextmanager
def installed(entries, mutations=None, extra=None):
    """Bind every entry's body onto its live owner for the block; yields
    {key: the body bound}. `extra(binder, built)` binds anything more."""
    mutations = mutations or {}
    check_mutations(entries, mutations)
    binder = Binder()
    try:
        built = {}
        for e in entries:
            built[e.key] = build(e, mutations.get(e.key))
        for e in entries:
            binder.bind(e.owner(), e.attr, built[e.key])
        if extra is not None:
            extra(binder, built)
        yield built
    finally:
        binder.restore()


_DOCUMENTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def without_docstrings(node):
    """`node` with every docstring removed, in place, and returned: the
    leading string statement of the function or class itself and of every
    def and class nested in it. Nothing else goes: a string statement that
    is not first in its body is a statement and stays (Ruling CPA-60: the
    comparison is of what a body DOES; a docstring's wording is prose, and
    a test must not pin it)."""
    for n in ast.walk(node):
        if isinstance(n, _DOCUMENTED) and ast.get_docstring(n, clean=False) is not None:
            del n.body[0]
    return node


def ast_of_function(obj) -> str:
    """The ast.dump of `obj`'s def, docstrings left out (without_docstrings):
    every statement, the signature and the decorators are in it."""
    return ast.dump(without_docstrings(ast.parse(source_text(obj)).body[0]))


def nested_def(obj, name: str) -> str:
    """The ast.dump of THE FunctionDef `name` nested in `obj`'s body: a
    closure compared on its own text, so an edit elsewhere in the enclosing
    function does not count. Exactly one may match."""
    found = [node for node in ast.walk(ast.parse(source_text(obj)))
             if isinstance(node, ast.FunctionDef) and node.name == name]
    assert len(found) == 1, "%d nested defs named %r" % (len(found), name)
    return ast.dump(without_docstrings(found[0]))


def live_function(entry: Entry):
    """The live body behind `entry`: a Python function defined in the
    owner's own module file, or None (absent, or not Python: a C
    descriptor, a binding)."""
    cur = current(entry.owner(), entry.attr)
    fn = inspect.unwrap(cur) if callable(cur) else cur
    if not isinstance(fn, types.FunctionType):
        return None
    if fn.__code__.co_filename != entry.owner_module().__file__:
        return None
    return fn


def compare_with_live(entries, ported, special=None):
    """(number checked, [mismatched keys]) for every entry not in `ported`.
    A non-ported key whose live body is not Python counts as a mismatch: it
    must be added to PORTED by the port that replaced it. `special`, key ->
    callable() -> (live dump, oracle dump), handles keys whose text is not a
    whole live function."""
    special = special or {}
    checked, mismatched = 0, []
    for e in entries:
        if e.key in ported:
            continue
        checked += 1
        if e.key in special:
            live, frozen = special[e.key]()
        else:
            fn = live_function(e)
            if fn is None:
                mismatched.append(e.key)
                continue
            live, frozen = ast_of_function(fn), ast_of_function(e.source())
        if live != frozen:
            mismatched.append(e.key)
    return checked, mismatched
