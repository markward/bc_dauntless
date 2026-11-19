"""Record the EvalFunc memo verdicts (native App layer Stage 9+10, Task 0,
R4; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§5.2 B-memo and §9 R4).

``ai_driver._memoisable_evalfunc`` decides, once per (node, EvalFunc),
whether a ConditionalAI's EvalFunc may be memoised. Track B ports it to C
(``aitree_memoisable``). Its verdict over every EvalFunc there is is the
contract: ``tests/fixtures/evalfunc_memoisable_vectors.json``, qualified
name -> bool, from today's Python.

The corpus (:func:`corpus`):

* every ``EvalFunc`` code object of every stock SDK module that defines one
  (found by name in the SDK source tree, ``tools/dev_sdk``, at record time
  only; the module list is stored, so a replay imports the same modules
  from the install, as the game loads them, and needs no SDK);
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

    uv run python tools/record_evalfunc_verdicts.py            # replay only
    uv run python tools/record_evalfunc_verdicts.py --record   # record

A re-record after Task 0 moves a contract: BLOCKED without Mark's ruling.
SDK-derived names only; no SDK source text is stored (spec §14 Q3).
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

EVAL_NAME = "EvalFunc"
ENGINE_MODULES = ("engine.wings.tree",)
EDGE_MODULE = "tests.helpers.evalfunc_corpus"


def sdk_eval_modules() -> list:
    """Dotted names of the SDK modules whose source defines an EvalFunc
    (record time only: reads the SDK through tools/dev_sdk)."""
    from tools import dev_sdk
    scripts = dev_sdk.sdk_root() / "Build" / "scripts"
    out = []
    for p in sorted(scripts.rglob("*.py")):
        try:
            text = p.read_text(errors="replace")
        except OSError:
            continue
        if "def " + EVAL_NAME in text:
            rel = p.relative_to(scripts).with_suffix("")
            out.append(".".join(rel.parts))
    return out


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


def eval_funcs(mod) -> list:
    """``[(qualified name, function), ...]`` for every EvalFunc code object
    reachable from `mod`'s own functions (and their classes' methods)."""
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
            out.append(("%s:%s#%d" % (mod.__name__, q, k),
                        _function(code, vars(mod))))
    return out


def corpus(sdk_modules) -> list:
    """``[(qualified name, callable), ...]``: the SDK modules'
    EvalFuncs, the engine's, then the edge cases (by attribute name)."""
    import importlib
    out = []
    for name in list(sdk_modules) + list(ENGINE_MODULES):
        out.extend(eval_funcs(importlib.import_module(name)))
    edge = importlib.import_module(EDGE_MODULE)
    for name in edge.CASES:
        out.append(("%s:%s" % (EDGE_MODULE, name), getattr(edge, name)))
    return out


def verdicts(sdk_modules) -> dict:
    from engine.appc import ai_driver
    return {name: bool(ai_driver._memoisable_evalfunc(fn))
            for name, fn in corpus(sdk_modules)}


if __name__ == "__main__":
    from tests.helpers import contract_vectors
    sys.exit(contract_vectors.run_recorder(
        "tests/unit/test_evalfunc_verdict_vectors.py",
        "evalfunc_memoisable_vectors.json", sys.argv[1:]))
