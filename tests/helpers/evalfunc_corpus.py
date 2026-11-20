"""Edge-case EvalFuncs for the memo verdict vectors (native App layer Stage
9+10, Task 0, R4; tools/record_evalfunc_verdicts.py).

No SDK EvalFunc nests a function, closes over a variable or is a builtin,
so the SDK corpus alone cannot pin those branches of
``ai_driver._memoisable_evalfunc``; these do. Our design (test corpus).
Do not edit a function here without re-recording R4 (BLOCKED after
Task 0): its verdict is a recorded contract.
"""
import App

GLOBAL_INDEX = 3


def pure(bOn):
    return 0 if bOn else 2


def reads_app(bOn):
    if bOn:
        return App.ArtificialIntelligence.US_ACTIVE
    return App.ArtificialIntelligence.US_DORMANT


def attr_names_only(pCond):
    return pCond.US_DONE + pCond.GetStatus()


def reads_global(bOn):
    return GLOBAL_INDEX if bOn else 0


def uses_builtin(bA, bB):
    return len([bA, bB]) and max(bA, bB)


def nested_global(bOn):
    def inner():
        return GLOBAL_INDEX
    return inner() if bOn else 2


def nested_lambda_pure(bOn):
    f = lambda x: x * 2                          # noqa: E731
    return f(bOn)


def deep_nested_global(bOn):
    def outer():
        def inner():
            return GLOBAL_INDEX
        return inner
    return outer()() if bOn else 2


def nested_freevar(bOn):
    def inner():
        return bOn
    return inner()


def _make_closure():
    seen = [0]

    def closed(bOn):
        seen[0] += 1
        return bOn
    return closed


closed = _make_closure()
builtin_len = len


class _NoGlobals:
    """Has ``__code__`` but no ``__globals__``."""
    __code__ = pure.__code__


no_globals = _NoGlobals()


class _NoCode:
    """A callable object with neither."""

    def __call__(self, bOn):
        return bOn


no_code = _NoCode()

#: The attribute names recorded, in order.
CASES = ("pure", "reads_app", "attr_names_only", "reads_global",
         "uses_builtin", "nested_global", "nested_lambda_pure",
         "deep_nested_global", "nested_freevar", "closed", "builtin_len",
         "no_globals", "no_code")
