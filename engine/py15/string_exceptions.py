"""Python 1.5 string exceptions, run under Python 3.

Python 1.5 could raise and catch a STRING::

    NoPlacementException = "No destination placement info"
    try:
        raise NoPlacementException
    except NoPlacementException:
        ...

The handler matches by the IDENTITY of the string object (in practice the
same name), and ``raise S, v`` / ``except S, e`` carry and bind the VALUE v
(None when there is none). Python 3 raises a TypeError at the ``raise``, and
another at the ``except``. The one stock site is
AI/PlainAI/FollowThroughWarp.py:145-161 (Quick Battle pursuit through warp,
#43).

``fix_string_exceptions(tree)`` is an AST transform that both SDK loaders
(tools/mission_harness.py and tests/conftest.py) run on every module tree
after the other 1.5 transforms, so a parsed ``.py`` and a lifted ``.pyc``
are treated alike. Like the source fixer it never sees a string or comment
as code: it works on the AST.

Scope (the narrow rule): a ``raise`` or an ``except`` clause is rewritten
only when its exception expression is, or (in a tuple) contains, a string
literal or a NAME that is assigned a string literal in the same function
(or class body), or at module level. Every other raise and except is left
exactly as it was, so no other module's code changes. The runtime helpers
below pass anything that is not a str through unchanged, so a name the rule
over-matches (assigned a string once, a class at the time of the raise)
behaves as before. Not covered: a string exception reached through an
attribute or defined in another module (``raise other.Error``); no stock
script does that.

The rewrites call this module through ``__import__(...)`` at the site, as
the loader's ``py2_cmp`` rewrite does, so nothing is added to the script's
namespace:

* ``raise S``      -> ``raise <h>.raise_(S)``
* ``raise S, v``   -> ``raise <h>.raise_(S, v)`` (the source fixer and the
  lifter both deliver it as ``raise S(v)``)
* ``except S:`` / ``except (S, T):`` -> ``except <h>.match(S):`` / ``(S, T)``
* ``except S, e:`` -> as above, with ``e = <h>.value(e)`` first in the body,
  so ``e`` is the value raised, as in 1.5 (an instance of a class is kept).
"""
from __future__ import annotations

import ast

__all__ = ["Py15StringException", "fix_string_exceptions", "match",
           "raise_", "value"]

_MODULE = __name__


class Py15StringException(Exception):
    """Base of the per-string classes. ``string`` is the 1.5 exception
    object, ``value`` the value raised with it."""
    string = None

    def __init__(self, value=None):
        super().__init__(value)
        self.value = value

    def __str__(self):
        if self.value is None:
            return str(self.string)
        return "%s: %s" % (self.string, self.value)


# id(string) -> (string, class). The string is held so its id stays its own.
_classes: dict = {}


def _class_for(s: str):
    entry = _classes.get(id(s))
    if entry is None or entry[0] is not s:
        cls = type("Py15StringException", (Py15StringException,),
                   {"string": s, "__module__": _MODULE})
        entry = _classes[id(s)] = (s, cls)
    return entry[1]


_NO_VALUE = object()


def raise_(exc, val=_NO_VALUE):
    """What a rewritten ``raise exc`` / ``raise exc, val`` raises."""
    if isinstance(exc, str):
        return _class_for(exc)(None if val is _NO_VALUE else val)
    if val is _NO_VALUE:
        return exc
    return exc(val)          # what ``raise X(v)`` did before the rewrite


def match(spec):
    """An ``except`` clause's exception expression, strings mapped to their
    classes (tuples, nested as 1.5 allowed, element by element)."""
    if isinstance(spec, str):
        return _class_for(spec)
    if isinstance(spec, tuple):
        return tuple(match(s) for s in spec)
    return spec


def value(caught):
    """What 1.5 bound in ``except S, e``: a string exception's value, any
    other exception unchanged."""
    if isinstance(caught, Py15StringException):
        return caught.value
    return caught


# ── the transform ───────────────────────────────────────────────────────────

_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _string_names(body) -> frozenset:
    """Names assigned a string literal in this scope's own statements (not
    in nested functions, classes or lambdas)."""
    names = set()
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, _SCOPES):
            continue
        if (isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        stack.extend(ast.iter_child_nodes(node))
    return frozenset(names)


def _helper(attr, args, like):
    call = ast.Call(
        func=ast.Attribute(
            value=ast.Call(
                func=ast.Name(id="__import__", ctx=ast.Load()),
                args=[ast.Constant(value=_MODULE), ast.Constant(value=None),
                      ast.Constant(value=None),
                      ast.Tuple(elts=[ast.Constant(value=attr)],
                                ctx=ast.Load())],
                keywords=[]),
            attr=attr, ctx=ast.Load()),
        args=args, keywords=[])
    return ast.copy_location(call, like)


class _Fix(ast.NodeTransformer):
    def __init__(self, module_names):
        self._module = module_names
        self._names = [module_names]

    def _stringy(self, node) -> bool:
        if isinstance(node, ast.Constant):
            return isinstance(node.value, str)
        if isinstance(node, ast.Name):
            return node.id in self._names[-1] or node.id in self._module
        if isinstance(node, ast.Tuple):
            return any(self._stringy(e) for e in node.elts)
        return False

    def _scoped(self, node, body):
        self._names.append(_string_names(body))
        try:
            self.generic_visit(node)
        finally:
            self._names.pop()
        return node

    def visit_FunctionDef(self, node):
        return self._scoped(node, node.body)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        return self._scoped(node, node.body)

    def visit_Lambda(self, node):
        return self._scoped(node, [node.body])

    def visit_Raise(self, node):
        self.generic_visit(node)
        exc = node.exc
        if exc is None or node.cause is not None:
            return node
        if self._stringy(exc):
            node.exc = _helper("raise_", [exc], exc)
        elif (isinstance(exc, ast.Call) and len(exc.args) == 1
              and not exc.keywords and self._stringy(exc.func)
              and not isinstance(exc.func, ast.Tuple)):
            # `raise S, v`, which the source fixer and the lifter both
            # deliver as `raise S(v)`.
            node.exc = _helper("raise_", [exc.func, exc.args[0]], exc)
        return node

    def visit_ExceptHandler(self, node):
        self.generic_visit(node)
        if node.type is None or not self._stringy(node.type):
            return node
        node.type = _helper("match", [node.type], node.type)
        if node.name:
            rebind = ast.Assign(
                targets=[ast.Name(id=node.name, ctx=ast.Store())],
                value=_helper("value", [ast.Name(id=node.name, ctx=ast.Load())],
                              node),
                lineno=node.lineno, col_offset=node.col_offset)
            node.body.insert(0, rebind)
        return node


def fix_string_exceptions(tree: ast.Module) -> ast.Module:
    """Rewrite the raises and excepts of string exceptions in ``tree`` (see
    the module docstring). The caller runs ``ast.fix_missing_locations``."""
    return _Fix(_string_names(tree.body)).visit(tree)
