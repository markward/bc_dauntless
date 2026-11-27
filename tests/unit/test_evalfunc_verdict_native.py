"""Native App layer Stage 9+10 Task B3: the EvalFunc memo verdict is C.

Spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §5.2
B-memo. ``_h.aitree_memoisable(fn)`` (native/src/host/evalfunc_verdict.cc)
makes ``_memoisable_evalfunc``'s reads in its order, every one through the
attribute / mapping protocol (the vector recorder's ``_EvalWrap`` exposes
``__code__`` / ``__globals__`` as properties); ``ai_driver.
_memoisable_evalfunc`` forwards to it (test callers). The walk's miss
stores the verdict in the node's row (``ain_memo_verdict_fn_addr`` +
``ain_memo_verdict``), never in ``__dict__``, only for the node's own kept
EvalFunc, and a write of ``_evaluation_function`` to another object drops
it (the address cannot outlive its function). Our design.

R4 (``test_evalfunc_verdict_vectors.py``) replays every recorded verdict.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import types

import pytest

import _dauntless_host as _h

from engine.appc import ai_driver
from engine.appc.ai import ConditionalAI, TGCondition
from tests.helpers import ai_fields

US_ACTIVE = ai_driver.US_ACTIVE
US_DORMANT = ai_driver.US_DORMANT


def _reference(fn):
    """`_memoisable_evalfunc`'s Python body as it was before Task B3,
    frozen here as the oracle of the read order (the R4 vectors pin the
    answers)."""
    code = getattr(fn, "__code__", None)
    if code is None:
        return False
    g = getattr(fn, "__globals__", None)
    if g is None:
        return False
    app = g.get("App")
    pending = [code]
    while pending:
        c = pending.pop()
        if c.co_freevars:
            return False
        for name in c.co_names:
            if name in g and g[name] is not app:
                return False
        pending.extend(k for k in c.co_consts
                       if isinstance(k, types.CodeType))
    return True


class _LogMap(dict):
    """A globals mapping that logs the protocol calls the verdict makes."""

    def __init__(self, data, log):
        super().__init__(data)
        self._log = log

    def get(self, key, default=None):
        self._log.append(("get", key))
        return super().get(key, default)

    def __contains__(self, key):
        self._log.append(("in", key))
        return super().__contains__(key)

    def __getitem__(self, key):
        self._log.append(("item", key))
        return super().__getitem__(key)


class _Wrap:
    """An `_EvalWrap`-style stand-in: `__code__` / `__globals__` are
    properties, each read logged."""

    def __init__(self, fn, log, globals_=None):
        self._fn = fn
        self._log = log
        self._g = fn.__globals__ if globals_ is None else globals_

    @property
    def __code__(self):
        self._log.append(("attr", "__code__"))
        return self._fn.__code__

    @property
    def __globals__(self):
        self._log.append(("attr", "__globals__"))
        return self._g

    def __call__(self, *args):
        return self._fn(*args)


def _module(src, name="_b3_mod"):
    ns = {"__name__": name}
    exec(compile(src, "<%s>" % name, "exec"), ns)      # noqa: S102
    return ns


_SOURCES = {
    "pure": "def EvalFunc(a, b):\n    return 1 if a and b else 2\n",
    "app": ("import App\n"
            "def EvalFunc(a):\n"
            "    return App.ArtificialIntelligence.US_ACTIVE if a else 2\n"),
    "global": "iIndex = 0\ndef EvalFunc(a):\n    return iIndex if a else 2\n",
    "attr_named_like_global": (
        "US_DONE = 3\n"
        "def EvalFunc(c):\n    return c.US_DONE\n"),
    "nested_global": ("G = 1\n"
                      "def EvalFunc(a):\n"
                      "    def mid():\n"
                      "        def leaf():\n"
                      "            return G\n"
                      "        return leaf()\n"
                      "    return mid()\n"),
    "nested_pure": ("def EvalFunc(a, b):\n"
                    "    add = lambda x, y: x + y\n"
                    "    return add(a, b)\n"),
    "two_nested": ("G = 1\n"
                   "def EvalFunc(a):\n"
                   "    f = lambda: a\n"
                   "    g = lambda: G\n"
                   "    return g()\n"),
    "app_is_another": ("import App\nApp2 = App\n"
                       "def EvalFunc(a):\n    return App2.US\n"),
}


# ── the binding ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key", sorted(_SOURCES))
def test_the_binding_answers_as_the_reference(key):
    fn = _module(_SOURCES[key])["EvalFunc"]
    want = _reference(fn)
    got = _h.aitree_memoisable(fn)
    assert got is want, (key, got, want)


def test_the_forwarder_is_the_binding():
    fn = _module(_SOURCES["pure"])["EvalFunc"]
    assert ai_driver._memoisable_evalfunc(fn) is True
    assert ai_driver._memoisable_evalfunc(len) is False
    assert ai_driver._memoisable_evalfunc(None) is False


def test_objects_without_code_or_globals_are_declined():
    class NoGlobals:
        __code__ = _module(_SOURCES["pure"])["EvalFunc"].__code__

    class CodeNone:
        __code__ = None

    class GlobalsNone:
        __code__ = NoGlobals.__code__
        __globals__ = None

    for obj in (None, len, object(), NoGlobals(), CodeNone(), GlobalsNone()):
        assert _h.aitree_memoisable(obj) is False, obj


def test_a_closure_is_declined():
    def make(t):
        def EvalFunc(a):
            return a > t
        return EvalFunc
    assert _h.aitree_memoisable(make(1)) is False


@pytest.mark.parametrize("key", sorted(_SOURCES))
def test_a_wrapper_reads_in_the_reference_order(key):
    """`_EvalWrap`: the verdict is the function's, and the attribute and
    mapping reads are made in the reference's order (the C side never takes
    a function fast path, review M4)."""
    fn = _module(_SOURCES[key])["EvalFunc"]
    want_log, got_log = [], []
    want = _reference(_Wrap(fn, want_log, _LogMap(fn.__globals__, want_log)))
    got = _h.aitree_memoisable(
        _Wrap(fn, got_log, _LogMap(fn.__globals__, got_log)))
    assert got is want is _reference(fn)
    assert got_log == want_log


def test_a_non_attribute_error_from_code_propagates():
    class Bad:
        @property
        def __code__(self):
            raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        _h.aitree_memoisable(Bad())
    with pytest.raises(RuntimeError):
        _reference(Bad())


def test_an_attribute_error_from_code_is_a_decline():
    class Missing:
        @property
        def __code__(self):
            raise AttributeError("__code__")
    assert _h.aitree_memoisable(Missing()) is False


# ── the verdict in the row ──────────────────────────────────────────────────

class _Cond(TGCondition):
    def __init__(self, status=0):
        super().__init__()
        ai_fields.set(self, "_status", status)


def _conditional(conds, fn):
    ai = ConditionalAI()
    for c in conds:
        ai.AddCondition(c)
    ai.SetEvaluationFunction(fn)
    return ai


def _row(ai):
    return _h.combat_dump(handle_of(ai))


def _refresh(ai):
    ai_driver._refresh_conditional_status(ai)


def test_the_verdict_is_stored_in_the_row_not_the_dict():
    fn = _module(_SOURCES["app"])["EvalFunc"]
    ai = _conditional([_Cond(1)], fn)
    assert _row(ai)["ain_memo_verdict_fn_addr"] == 0
    _refresh(ai)
    r = _row(ai)
    assert r["ain_memo_verdict_fn_addr"] == id(fn)
    assert r["ain_memo_verdict"] == 1
    assert "_evalfn_memoisable" not in ai.__dict__


def test_a_declined_verdict_is_stored_too():
    fn = _module(_SOURCES["global"])["EvalFunc"]
    ai = _conditional([_Cond(1)], fn)
    _refresh(ai)
    r = _row(ai)
    assert r["ain_memo_verdict_fn_addr"] == id(fn)
    assert r["ain_memo_verdict"] == 0
    assert "_evalfn_memoisable" not in ai.__dict__


def test_the_verdict_is_taken_once_per_node_and_function():
    """A declined function misses on every refresh; its `__code__` is read
    at the first miss only."""
    log = []
    fn = _Wrap(_module(_SOURCES["global"])["EvalFunc"], log)
    c = _Cond(1)
    ai = _conditional([c], fn)
    for k in range(4):
        ai_fields.set(c, "_status", k)
        _refresh(ai)
    assert log.count(("attr", "__code__")) == 1, log
    assert _row(ai)["ain_memo_verdict_fn_addr"] == id(fn)


def test_a_patched_forwarder_is_not_seen_by_the_walk(monkeypatch):
    """`_memoisable_evalfunc` is a forwarder for test callers (spec §5.2
    B-memo): the walk runs the C verdict, so a patch of the name is not
    called (as a class i forwarder, test_stage5a_walk_seams.py)."""
    called = []
    monkeypatch.setattr(ai_driver, "_memoisable_evalfunc",
                        lambda fn: called.append(fn) or False)
    fn = _module(_SOURCES["pure"])["EvalFunc"]
    ai = _conditional([_Cond(1), _Cond(1)], fn)
    _refresh(ai)
    assert called == []
    assert _row(ai)["ain_memo_verdict"] == 1
    assert _row(ai)["ain_memo_set"] == 1


def test_another_evalfunc_drops_the_verdict():
    """The row's address cannot outlive its function: writing
    `_evaluation_function` to another object clears the verdict (the old
    function may die and a new one reuse its address); writing the same
    one keeps it."""
    a = _module(_SOURCES["pure"], "_b3_a")["EvalFunc"]
    b = _module(_SOURCES["global"], "_b3_b")["EvalFunc"]
    ai = _conditional([_Cond(1), _Cond(1)], a)
    _refresh(ai)
    assert _row(ai)["ain_memo_verdict_fn_addr"] == id(a)
    ai.SetEvaluationFunction(a)
    assert _row(ai)["ain_memo_verdict_fn_addr"] == id(a)
    ai.SetEvaluationFunction(b)
    assert _row(ai)["ain_memo_verdict_fn_addr"] == 0
    _refresh(ai)
    r = _row(ai)
    assert r["ain_memo_verdict_fn_addr"] == id(b) and r["ain_memo_verdict"] == 0
    ai.SetEvaluationFunction(None)
    assert _row(ai)["ain_memo_verdict_fn_addr"] == 0


def test_an_evalfunc_that_is_not_the_nodes_is_not_stored():
    """`_eval_conditional(ai, fn, args)` with a function the node does not
    keep: the verdict is taken (and used) but not stored, since nothing
    keeps that function alive for the row's address."""
    own = _module(_SOURCES["pure"], "_b3_own")["EvalFunc"]
    other = _module(_SOURCES["global"], "_b3_other")["EvalFunc"]
    ai = _conditional([_Cond(1), _Cond(1)], own)
    assert ai_driver._eval_conditional(ai, other, [1]) == 0
    assert _row(ai)["ain_memo_verdict_fn_addr"] == 0
    assert _row(ai)["ain_memo_set"] == 0          # declined: no memo entry
