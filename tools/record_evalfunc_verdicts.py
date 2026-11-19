"""The EvalFunc memo verdict corpus (native App layer Stage 9+10, Task 0,
R4; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§5.2 B-memo and §9 R4).

``ai_driver._memoisable_evalfunc`` decides, once per (node, EvalFunc),
whether a ConditionalAI's EvalFunc may be memoised. Its verdict over every
EvalFunc there is is the contract: ``tests/fixtures/
evalfunc_memoisable_vectors.json``, qualified name -> bool, recorded at
Task 0 from the Python verdict.

REPLAY ONLY since Stage 9+10 CLEANUP-C: the verdict's body is C since Task
B3 (``aitree_memoisable``), so a recording would record the C answer; the
``--record`` entry point and the record-time SDK scan went with it (as
Task D6 did for R8-R11). What is left is the corpus the replay
(``tests/unit/test_evalfunc_verdict_vectors.py``) rebuilds:

* every ``EvalFunc`` code object of each stock SDK module the file lists
  (``sdk_modules``, stored at record time; imported from the install, as
  the game loads them, so no SDK is needed);
* the engine's (``engine.wings.tree``);
* the edge cases of ``tests/helpers/evalfunc_corpus.py`` (nested code
  objects, closures, App reads, objects without ``__code__`` /
  ``__globals__``), which no SDK EvalFunc exercises.

An EvalFunc nested in a function (the AIEditor's ``CreateAI``) has no
function object until its enclosing call runs, so the verdict is taken on a
real function built from its code object and the module's globals (after
import: ChainFollow's module-level ``iIndex`` is there), with empty cells
for any free variable. A qualified
name is ``<module>:<co_qualname>#<k>``, `k` the occurrence of that qualname
in a depth-first walk of the module's functions in definition order.

A moved verdict is BLOCKED without Mark's ruling. SDK-derived names only;
no SDK source text is stored (spec §14 Q3).
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

EVAL_NAME = "EvalFunc"
ENGINE_MODULES = ("engine.wings.tree",)
EDGE_MODULE = "tests.helpers.evalfunc_corpus"


def _function(code, globals_):
    """A real function object for an EvalFunc code object (review M4: the
    verdict is replayed on what the walk is given, a function, so a C
    verdict with a function fast path gives the same answer). A nested
    EvalFunc with free variables gets empty cells: the verdict reads only
    ``__code__`` and ``__globals__``."""
    closure = tuple(types.CellType() for _ in code.co_freevars) or None
    return types.FunctionType(code, globals_, code.co_name, None, closure)


def _codes(code):
    """`code` and every code object nested in it, depth first, in
    co_consts order."""
    yield code
    for k in code.co_consts:
        if isinstance(k, types.CodeType):
            yield from _codes(k)


def eval_funcs(mod, name=None) -> list:
    """``[(qualified name, function), ...]`` for every EvalFunc code object
    reachable from `mod`'s own functions (and their classes' methods),
    named under `name` (default ``mod.__name__``): the name the corpus asked
    for, since a module first loaded by a bare implicit-relative import
    (the SDK's ``BasicAttack``: ``__import__("FedAttack")``) keeps that bare
    ``__name__`` under its qualified name too."""
    if name is None:
        name = mod.__name__
    roots = []
    for value in list(vars(mod).values()):
        if isinstance(value, types.FunctionType) and \
                value.__globals__ is vars(mod):
            roots.append(value.__code__)
        elif isinstance(value, type) and value.__module__ == mod.__name__:
            for attr in vars(value).values():
                if isinstance(attr, types.FunctionType):
                    roots.append(attr.__code__)
    seen, out, counts = set(), [], {}
    for root in roots:
        for code in _codes(root):
            if code.co_name != EVAL_NAME or id(code) in seen:
                continue
            seen.add(id(code))
            q = code.co_qualname
            k = counts.get(q, 0)
            counts[q] = k + 1
            out.append(("%s:%s#%d" % (name, q, k),
                        _function(code, vars(mod))))
    return out


def corpus(sdk_modules) -> list:
    """``[(qualified name, callable), ...]``: the SDK modules'
    EvalFuncs, the engine's, then the edge cases (by attribute name)."""
    import importlib
    out = []
    for name in list(sdk_modules) + list(ENGINE_MODULES):
        out.extend(eval_funcs(importlib.import_module(name), name))
    edge = importlib.import_module(EDGE_MODULE)
    for name in edge.CASES:
        out.append(("%s:%s" % (EDGE_MODULE, name), getattr(edge, name)))
    return out


def verdicts(sdk_modules) -> dict:
    from engine.appc import ai_driver
    return {name: bool(ai_driver._memoisable_evalfunc(fn))
            for name, fn in corpus(sdk_modules)}

