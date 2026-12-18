"""The ConditionalAI evaluation memo, and the gate that keeps it sound.

_refresh_conditional_status reuses an EvalFunc's answer when the condition
statuses are unchanged. Measured at 100 ships, 99.9% of refreshes are handed
identical statuses, so the call is almost always recomputing a known answer.

This is a correctness-preserving simplification, NOT a measured speed-up -- see
the sizing note in ai_driver.py. These tests therefore guard the thing that
actually matters about it: that it never returns a stale answer.

Soundness needs the EvalFunc to depend on nothing but its arguments. A corpus
scan found 450 of 458 SDK/engine evaluation functions pure; the 8 exceptions
are AI/Compound/ChainFollow.py, whose EvalFuncs read a module-level global
`iIndex` that CreateAI assigns. So the memo is gated per function, and both
halves are covered here: that it memoises, and that the gate declines what it
must decline.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import _dauntless_host as _h

from engine.appc import ai_driver
from engine.appc.ai_driver import (_memoisable_evalfunc,
                                   US_ACTIVE, US_DORMANT, US_DONE)
from engine.appc.ai import ArtificialIntelligence, ConditionalAI, TGCondition
from tests.helpers import ai_fields


def _eval_conditional(*args):
    """Resolved at call time (a test may patch ai_driver's)."""
    return ai_driver._eval_conditional(*args)


def _refresh_conditional_status(ai):
    return ai_driver._refresh_conditional_status(ai)


def _memo_set(ai):
    """The node row's ain_memo_set (Stage 5c Task 4: the memo lives in the
    row; `_evalfn_cache` is its view)."""
    return _h.combat_dump(handle_of(ai))["ain_memo_set"]


def _native_counts():
    import _dauntless_host
    return tuple(_dauntless_host.aitree_conditional_counts())


class _Cond(TGCondition):
    """Stands in for a ConditionScript: a status somebody else updates. A
    TGCondition (Stage 5c Task 7, plan P7, pre-flight PF1: the walk reads a
    condition's row and raises on one with none), driven through `_status`
    directly, so no handler runs: the memo is precisely about what happens
    between the pushes a real ConditionScript makes. `.status` is a view of
    `_status` (a property here, never a class-level `_status`, which would
    hide the mirrored field)."""
    def __init__(self, status=0):
        super().__init__()
        ai_fields.set(self, "_status", status)

    @property
    def status(self):
        return ai_fields.get(self, "_status")

    @status.setter
    def status(self, value):
        ai_fields.set(self, "_status", value)


def _conditional(conds, fn):
    ai = ConditionalAI()
    for c in conds:
        ai.AddCondition(c)
    ai.SetEvaluationFunction(fn)
    return ai


# ── the gate ────────────────────────────────────────────────────────────────

def test_a_pure_evalfunc_is_memoisable():
    """The shape 450 of 458 SDK functions have: reads only its parameters."""
    def EvalFunc(a, b):
        if a and b:
            return 1
        return 2
    assert _memoisable_evalfunc(EvalFunc) is True


def test_an_evalfunc_reading_a_module_global_is_declined():
    """The ChainFollow shape. `iIndex` is a module global CreateAI writes, so
    identical condition statuses do NOT imply an identical answer."""
    src = (
        "iIndex = 0\n"
        "def EvalFunc(bShipExists):\n"
        "    if (iIndex <= 7) or not bShipExists:\n"
        "        return 2\n"
        "    return 1\n"
    )
    ns = {}
    exec(compile(src, "<chainfollow-like>", "exec"), ns)
    assert _memoisable_evalfunc(ns["EvalFunc"]) is False


def test_an_evalfunc_closing_over_a_free_variable_is_declined():
    def make(threshold):
        def EvalFunc(a):
            return 1 if a > threshold else 2
        return EvalFunc
    assert _memoisable_evalfunc(make(3)) is False


def test_reading_App_is_still_memoisable():
    """Every SDK EvalFunc opens with App.ArtificialIntelligence.US_ACTIVE and
    friends. If App disqualified a function the gate would decline all 458 and
    the memo would silently never fire -- which is the failure mode that looks
    exactly like success."""
    src = (
        "import App\n"
        "def EvalFunc(a):\n"
        "    ACTIVE = App.ArtificialIntelligence.US_ACTIVE\n"
        "    DORMANT = App.ArtificialIntelligence.US_DORMANT\n"
        "    return ACTIVE if a else DORMANT\n"
    )
    ns = {}
    exec(compile(src, "<sdk-like>", "exec"), ns)
    assert _memoisable_evalfunc(ns["EvalFunc"]) is True


def test_a_builtin_is_declined_rather_than_crashing():
    assert _memoisable_evalfunc(len) is False
    assert _memoisable_evalfunc(None) is False


# ── the memo ────────────────────────────────────────────────────────────────
#
# HOW TO COUNT CALLS WITHOUT DESTROYING THE THING UNDER TEST
#
# The obvious spelling --
#     calls = []
#     def EvalFunc(a, b):
#         calls.append((a, b))
# -- makes EvalFunc a CLOSURE over `calls`, which _memoisable_evalfunc
# correctly declines. The counter would then guarantee the function is never
# memoised, and every "it was memoised" assertion below would be measuring the
# un-memoised path while appearing to pass.
#
# A mutable default argument is neither a free variable nor a module global, so
# a function carrying one still passes the gate. `args` is the condition list,
# which is shorter than the signature, so the default is never overwritten.
#
# The US_* constants are bound as defaults for the same reason: read directly
# they are module globals of THIS file and the gate declines them too. Real SDK
# EvalFuncs reach them as App.ArtificialIntelligence.US_ACTIVE -- an attribute
# chain, so only `App` is a global -- which is why the corpus passes.

def test_unchanged_conditions_do_not_re_run_the_evalfunc():
    def EvalFunc(a, b, calls=[], ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
        calls.append((a, b))
        return ACTIVE if (a and b) else DORMANT

    assert _memoisable_evalfunc(EvalFunc), "the counter defeated the gate"
    c1, c2 = _Cond(1), _Cond(1)
    ai = _conditional([c1, c2], EvalFunc)

    for _ in range(20):
        _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_ACTIVE
    n = len(EvalFunc.__defaults__[0])
    assert n == 1, "EvalFunc ran %d times for one unchanging input" % n


def test_a_changed_condition_re_runs_it_and_changes_the_status():
    def EvalFunc(a, b, calls=[], ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
        calls.append((a, b))
        return ACTIVE if (a and b) else DORMANT

    assert _memoisable_evalfunc(EvalFunc)
    calls = EvalFunc.__defaults__[0]
    c1, c2 = _Cond(1), _Cond(1)
    ai = _conditional([c1, c2], EvalFunc)

    _refresh_conditional_status(ai)
    _refresh_conditional_status(ai)     # settle, so the counts below are memo hits
    assert ai_fields.attr(ai, "_status") == US_ACTIVE
    assert len(calls) == 1

    c2.status = 0                      # the event-driven update the memo must see
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_DORMANT
    assert len(calls) == 2
    _refresh_conditional_status(ai)
    assert len(calls) == 2, "re-ran for an input it had just seen"

    c2.status = 1                      # ...and back again
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_ACTIVE
    assert len(calls) == 3


def test_an_impure_evalfunc_is_re_run_every_time():
    """The gate has to actually bite: a declined function must never be
    memoised, or ChainFollow strands on a stale answer."""
    src = (
        "iIndex = 0\n"
        "def EvalFunc(a):\n"
        "    return 1 if (iIndex > 7 and a) else 2\n"
    )
    ns = {}
    exec(compile(src, "<chainfollow-like>", "exec"), ns)
    fn = ns["EvalFunc"]
    assert _memoisable_evalfunc(fn) is False

    c = _Cond(1)
    ai = _conditional([c], fn)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == 2
    ns["iIndex"] = 9                   # the global moves; conditions do not
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == 1, "memoised an impure EvalFunc and went stale"


def test_swapping_the_evaluation_function_invalidates_the_memo():
    c = _Cond(1)
    # Memoisable spellings, so the swap is tested against a LIVE cache entry.
    ai = _conditional([c], lambda a, ACTIVE=US_ACTIVE: ACTIVE)
    assert _memoisable_evalfunc(ai._evaluation_function)
    _refresh_conditional_status(ai)
    _refresh_conditional_status(ai)   # settle, so there is a cache entry to invalidate
    assert ai_fields.attr(ai, "_status") == US_ACTIVE
    ai.SetEvaluationFunction(lambda a, DORMANT=US_DORMANT: DORMANT)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_DORMANT


def test_the_contained_done_fold_is_not_cached():
    """The fold reads ai_fields.attr(_contained_ai, "_status"), which is NOT part of the key, so
    caching it would let a finished child stay invisible forever. This is the
    subtle half: the memo stores the EvalFunc's own answer, pre-fold."""
    child = ArtificialIntelligence()     # a node (Stage 5c P7: it has a row)
    ai_fields.set(child, "_status", US_ACTIVE)
    c = _Cond(1)
    # MUST be memoisable, or this test is vacuous: a declined EvalFunc is
    # recomputed every call, so a fold wrongly moved INSIDE the memo would
    # still produce the right answer here and the test would pass. Verified by
    # calibration -- with a plain `lambda a: US_ACTIVE` (declined, because
    # US_ACTIVE is a module global of this file) moving the fold into
    # _eval_conditional broke nothing across 208 tests.
    ai = _conditional([c], lambda a, ACTIVE=US_ACTIVE: ACTIVE)
    assert _memoisable_evalfunc(ai._evaluation_function), (
        "the EvalFunc is declined, so the cached path is never taken and this "
        "test cannot see the defect it exists to catch")
    ai_fields.set(ai, "_contained_ai", child)

    _refresh_conditional_status(ai)
    _refresh_conditional_status(ai)   # settle: the next call must be a memo HIT
    assert ai_fields.attr(ai, "_status") == US_ACTIVE

    ai_fields.set(child, "_status", US_DONE)  # changes with no condition change at all
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_DONE, "the DONE fold was cached along with the eval"


def test_a_raising_evalfunc_is_retried_rather_than_pinned_dormant():
    """An EXCEPTION is not a pure function of the arguments, so it is the one
    answer the memo must not keep.

    The memo's whole soundness argument is "same arguments => same answer", and
    that holds for what an EvalFunc RETURNS. It does not hold for what it
    raises: a condition script whose target has just been destroyed, or whose
    GetStatus momentarily hands back something unindexable, raises once and
    works thereafter. Caching US_DORMANT for that would pin the branch dormant
    for as long as the conditions hold steady -- 99.9% of ticks -- and the
    pre-memo code retried every tick.

    So the exception path deliberately does not write the cache. The cost is one
    call per tick for a function that is failing anyway.
    """
    def EvalFunc(a, calls=[], ACTIVE=US_ACTIVE):
        calls.append(a)
        if len(calls) < 3:
            raise RuntimeError("boom")     # transient, as a real one would be
        return ACTIVE

    c = _Cond(1)
    ai = _conditional([c], EvalFunc)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_DORMANT
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_DORMANT
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_ACTIVE, (
        "the EvalFunc stopped raising but the memo kept serving its cached "
        "failure; the branch is dormant forever")
    assert len(EvalFunc.__defaults__[0]) == 3


def test_none_return_is_dormant_and_reusable():
    """None IS a return value, so purity applies to it and it is memoised --
    unlike the raising case above, which deliberately is not."""
    def EvalFunc(a, calls=[]):
        calls.append(a)
        return None

    ai = _conditional([_Cond(1)], EvalFunc)
    _refresh_conditional_status(ai)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_DORMANT
    assert len(EvalFunc.__defaults__[0]) == 1


def test_the_memoisable_verdict_is_re_taken_when_the_evalfunc_is_swapped():
    """The verdict is per FUNCTION, and SetEvaluationFunction can change it.

    A declined function leaves the cache empty, so a re-check condition written
    as "the cached entry names a different function" can never fire -- there is
    no cached entry. The node would then carry a False verdict (the row's
    ain_memo_verdict since Stage 9+10 Task B3) forever and the replacement function, however pure, is never memoised.
    Lost saving only, never a wrong answer, which is why nothing else here
    would notice.
    """
    src = "iIndex = 0\ndef EvalFunc(a):\n    return 1 if iIndex else 2\n"
    ns = {}
    exec(compile(src, "<chainfollow-like>", "exec"), ns)      # noqa: S102
    declined = ns["EvalFunc"]
    assert _memoisable_evalfunc(declined) is False

    ai = _conditional([_Cond(1)], declined)
    _refresh_conditional_status(ai)
    _refresh_conditional_status(ai)

    def Pure(a, calls=[], ACTIVE=US_ACTIVE):
        calls.append(a)
        return ACTIVE

    assert _memoisable_evalfunc(Pure) is True
    ai.SetEvaluationFunction(Pure)
    for _ in range(5):
        _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_ACTIVE
    n = len(Pure.__defaults__[0])
    assert n == 1, (
        "the replacement EvalFunc ran %d times for one unchanging input -- the "
        "memoisable verdict stayed stuck on the previous function's" % n)


def test_a_stub_condition_status_is_never_written_into_the_memo_key():
    """The key comparison is the one `==` among these caches, and _Stub.__eq__
    (engine/core/ids.py) returns True for ANY other stub. So a condition whose
    GetStatus fell through to TGObject.__getattr__ would make every later key
    compare equal to the cached one and pin the memo permanently.

    Since Stage 7c Task 3 a condition's `_status` is OwnedScalar(int) (spec
    2026-11-18-native-app-stage7c §2 row 11, §8.2): a stub is REFUSED at the
    write (TypeError, counted), so no key can ever hold one.
    """
    from engine.core.ids import _Stub

    cond = TGCondition()
    with pytest.raises(TypeError):
        ai_fields.set(cond, "_status", _Stub("GetStatus", "ConditionScript"))
    assert ai_fields.attr(cond, "_status") == 0

    def EvalFunc(a, ACTIVE=US_ACTIVE):
        return ACTIVE

    assert _memoisable_evalfunc(EvalFunc)
    ai = _conditional([cond], EvalFunc)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_evalfn_cache")[1] == (0,) and type(ai_fields.attr(ai, "_evalfn_cache")[1][0]) is int


def test_scalar_condition_statuses_still_reach_the_memo():
    """Calibration for the guard above: it must not decline the real world.
    Every ConditionScript returns a plain int, so the memo has to keep firing."""
    def EvalFunc(a, b, calls=[], ACTIVE=US_ACTIVE):
        calls.append((a, b))
        return ACTIVE

    ai = _conditional([_Cond(1), _Cond(0)], EvalFunc)
    for _ in range(5):
        _refresh_conditional_status(ai)
    assert len(EvalFunc.__defaults__[0]) == 1, "the guard declined a plain int"


def test_a_global_read_hidden_in_a_nested_function_is_declined():
    """The gate inspects fn.__code__.co_names -- but a lambda or nested def
    inside the EvalFunc compiles to its OWN code object, so its LOAD_GLOBALs
    never appear in the outer co_names. Such a function reads live module state
    while presenting as pure, and the memo would then pin its first answer
    forever: the ChainFollow-shaped stall the gate exists to prevent.

    No shipped SDK EvalFunc nests a function today, which is exactly why this
    needs a test -- the corpus cannot fail it for us.
    """
    src = (
        "GLOB = 1\n"
        "def outer(a, b):\n"
        "    inner = lambda: GLOB\n"      # global read, hidden one level down
        "    return 1 if inner() else 2\n"
    )
    ns = {}
    exec(compile(src, "<nested>", "exec"), ns)          # noqa: S102
    assert not _memoisable_evalfunc(ns["outer"]), (
        "a global read inside a nested code object was not seen by the gate")


def test_a_global_read_inside_a_nested_def_is_declined():
    """Same hole, reached through `def` rather than `lambda`, and one level
    deeper -- the walk has to recurse, not just look one level down."""
    src = (
        "GLOB = 1\n"
        "def outer(a, b):\n"
        "    def mid():\n"
        "        def leaf():\n"
        "            return GLOB\n"
        "        return leaf()\n"
        "    return 1 if mid() else 2\n"
    )
    ns = {}
    exec(compile(src, "<nested>", "exec"), ns)          # noqa: S102
    assert not _memoisable_evalfunc(ns["outer"])


def test_a_nested_function_touching_nothing_global_is_still_admitted():
    """The recursion must not decline everything it walks into -- a nested
    helper that reads only its arguments leaves the function pure."""
    src = (
        "def outer(a, b):\n"
        "    add = lambda x, y: x + y\n"
        "    return add(a, b)\n"
    )
    ns = {}
    exec(compile(src, "<nested>", "exec"), ns)          # noqa: S102
    assert _memoisable_evalfunc(ns["outer"])


# ── condition reads and the rules around the memo ───────────────────────────

def test_an_evalfunc_raising_a_base_exception_propagates():
    """`except Exception` is the catch: a BaseException that is not an
    Exception (KeyboardInterrupt, SystemExit) escapes, and nothing is cached."""
    class Stop(BaseException):
        pass

    def EvalFunc(a, Stop=Stop):
        raise Stop()

    ai = _conditional([_Cond(1)], EvalFunc)
    ai_fields.set(ai, "_status", US_ACTIVE)
    with pytest.raises(Stop):
        _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_ACTIVE
    with pytest.raises(AttributeError):
        ai_fields.attr(ai, "_evalfn_cache")
    assert _memo_set(ai) == 0
    assert "_evalfn_memoisable" not in ai.__dict__
    assert _h.combat_dump(handle_of(ai))["ain_memo_verdict_fn_addr"] == 0


def test_an_unparseable_status_escapes_int():
    """`int(status)` is outside the try: a value it rejects raises."""
    ai = _conditional([_Cond(1)], lambda a: "busy")
    with pytest.raises(ValueError):
        _refresh_conditional_status(ai)


def test_a_status_written_directly_is_seen():
    """A test (or an SDK script reaching past SetStatus) writes `_status`
    directly: no handler runs and no event is posted, and the next refresh
    still sees it. Natively that is the direct read of a stock condition."""
    c = TGCondition()

    def EvalFunc(a, calls=[], ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
        calls.append(a)
        return ACTIVE if a else DORMANT

    ai = _conditional([c], EvalFunc)
    before = _native_counts()
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_DORMANT
    ai_fields.set(c, "_status", 3)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_ACTIVE
    _refresh_conditional_status(ai)              # memo hit on (3,)
    assert EvalFunc.__defaults__[0] == [0, 3]
    after = _native_counts()
    assert after[0] - before[0] == 3 and after[1] - before[1] == 3


@pytest.mark.parametrize("statuses, expected", [
    ([0, 0], US_DORMANT), ([0, 2], US_ACTIVE), ([-1], US_ACTIVE),
    ([0], US_DORMANT), ([0.0, 0], US_DORMANT), ([False, True], US_ACTIVE),
])
def test_without_an_evalfunc_any_non_zero_condition_is_active(statuses,
                                                              expected):
    ai = ConditionalAI()
    for v in statuses:
        ai.AddCondition(_Cond(v))
    ai_fields.set(ai, "_status", 99)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == expected


def test_without_an_evalfunc_any_stops_at_the_first_non_zero():
    """`any(c.GetStatus() != 0 ...)` over statuses 0, 1, 1: ACTIVE. (Stage
    5c Task 7, pre-flight PF1: the order probe was a GetStatus override,
    which a TGCondition no longer runs, so only the result is pinned; the
    short-circuit is gtest AiWalk.NoEvalFuncIsAnyNonZeroCondition's.)"""
    ai = ConditionalAI()
    for v in (0, 1, 1):
        ai.AddCondition(_Cond(v))
    ai_fields.set(ai, "_status", 99)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_ACTIVE


def test_without_conditions_or_evalfunc_the_status_is_left_alone():
    ai = ConditionalAI()
    ai_fields.set(ai, "_status", 42)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == 42


def test_the_done_fold_needs_an_active_evaluation():
    """The fold only turns ACTIVE into DONE: a DORMANT answer stays DORMANT
    even with a finished contained AI."""
    child = ArtificialIntelligence()     # a node (Stage 5c P7: it has a row)
    ai_fields.set(child, "_status", US_DONE)
    ai = _conditional([_Cond(0)], lambda a, ACTIVE=US_ACTIVE,
                      DORMANT=US_DORMANT: ACTIVE if a else DORMANT)
    ai_fields.set(ai, "_contained_ai", child)
    _refresh_conditional_status(ai)
    assert ai_fields.attr(ai, "_status") == US_DORMANT


def test_the_memo_key_includes_the_function_args_and_answer():
    """The cache entry is `(fn, tuple(args), status)`: the very function, a
    tuple of the read statuses, and the pre-fold answer."""
    def EvalFunc(a, b, ACTIVE=US_ACTIVE):
        return ACTIVE

    ai = _conditional([_Cond(1), _Cond(0)], EvalFunc)
    _refresh_conditional_status(ai)
    fn, key, status = ai_fields.attr(ai, "_evalfn_cache")
    assert fn is EvalFunc and key == (1, 0) and type(key) is tuple
    assert status == US_ACTIVE and type(status) is int
    # The verdict is the row's (Stage 9+10 Task B3): the function's address
    # and True, nothing in the instance dict.
    row = _h.combat_dump(handle_of(ai))
    assert row["ain_memo_verdict_fn_addr"] == id(EvalFunc)
    assert row["ain_memo_verdict"] == 1
    assert "_evalfn_memoisable" not in ai.__dict__


def test_a_cached_answer_for_other_args_is_not_reused():
    """A cache entry for the same function but different statuses is a miss
    (the key compares `==`, element-wise). The entry is reached through
    EvalFunc calls (Stage 5c Task 4: the memo is the row's; pre-flight
    PF3)."""
    calls = []

    def EvalFunc(a, calls=calls, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
        calls.append(a)
        return ACTIVE if a else DORMANT

    c = _Cond(0)
    ai = _conditional([c], EvalFunc)
    _refresh_conditional_status(ai)
    assert calls == [0] and ai_fields.attr(ai, "_status") == US_DORMANT
    assert ai_fields.attr(ai, "_evalfn_cache") == (EvalFunc, (0,), US_DORMANT)
    c.status = 1
    _refresh_conditional_status(ai)
    assert calls == [0, 1] and ai_fields.attr(ai, "_status") == US_ACTIVE
    assert ai_fields.attr(ai, "_evalfn_cache") == (EvalFunc, (1,), US_ACTIVE)
    c.status = 1.0                       # 1 == 1.0: a hit on the int key
    _refresh_conditional_status(ai)
    assert calls == [0, 1] and ai_fields.attr(ai, "_status") == US_ACTIVE


def test_a_status_int_would_lose_is_refused_at_the_write():
    """Stage 7c Task 3 (spec §8.2, §9 trap 4): a condition status is
    OwnedScalar(int), so a value int() would lose (a fraction here) is
    refused at the write (TypeError, counted) and the row, the status and
    the memo are left as they were. (Before 7c it was stored and P14 kept it
    out of the key, re-running the EvalFunc.) A bool stores int(True):
    test_stage7c_ai_fields.py, test_ai_node_memos.py."""
    calls = []

    def EvalFunc(a, calls=calls, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
        calls.append(a)
        return ACTIVE if a else DORMANT

    c = _Cond(0)
    ai = _conditional([c], EvalFunc)
    _refresh_conditional_status(ai)
    assert _memo_set(ai) == 1
    with pytest.raises(TypeError):
        c.status = 1.5
    assert c.status == 0
    _refresh_conditional_status(ai)
    assert calls == [0] and ai_fields.attr(ai, "_status") == US_DORMANT
    assert ai_fields.attr(ai, "_evalfn_cache") == (EvalFunc, (0,), US_DORMANT)


def test_eval_conditional_returns_the_pre_fold_answer():
    """_eval_conditional itself, as _tick_conditional calls it."""
    def EvalFunc(a, ACTIVE=US_ACTIVE):
        return True
    ai = _conditional([_Cond(1)], EvalFunc)
    status = _eval_conditional(ai, EvalFunc, [1])
    assert status == 1 and type(status) is int
    assert _eval_conditional(ai, EvalFunc, [1]) == 1


def test_tick_conditional_reads_and_evaluates_through_s2(monkeypatch):
    """_tick_conditional's status reads: the EvalFunc path and the
    any-non-zero path, with the contained AI ticked only when ACTIVE. The
    contained AI is a foreign node type whose `_DISPATCH_BY_TYPE` handler
    records each walk of it (the walk dispatches a foreign type through
    that table; it does not look `tick_ai` up, Stage 5a Task 6a)."""
    from engine.appc.ai_driver import _tick_conditional

    class _Child(ArtificialIntelligence):
        """A NotStock node (Stage 5c P7: every node the walk reaches has a
        row): `_status` / `_has_focus` are the base's, set in __init__."""

        def __init__(self):
            super().__init__()
            ai_fields.set(self, "_contained_ai", None)

    ticked = []
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _Child,
                        lambda node, t: ticked.append(node) or US_ACTIVE)
    monkey_child = _Child()
    c = TGCondition()
    ai = _conditional([c], lambda a, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT:
                      ACTIVE if a else DORMANT)
    ai_fields.set(ai, "_contained_ai", monkey_child)
    before = _native_counts()
    assert _tick_conditional(ai, 0.0) == US_DORMANT and ticked == []
    ai_fields.set(c, "_status", 1)
    assert _tick_conditional(ai, 0.0) == US_ACTIVE and ticked == [
        monkey_child]
    bare = ConditionalAI()
    assert _tick_conditional(bare, 0.0) == US_DORMANT
    bare.AddCondition(_Cond(0))
    bare.AddCondition(c)
    ai_fields.set(bare, "_contained_ai", monkey_child)
    assert _tick_conditional(bare, 0.0) == US_ACTIVE
    assert ticked == [monkey_child, monkey_child]
    after = _native_counts()
    assert after[0] > before[0]


def test_a_nan_status_never_enters_the_memo():
    """A NaN condition status is refused at the write since Stage 7c Task 3
    (OwnedScalar(int): NaN is not integral), so it never reaches a key.
    (Before 7c the row stored it with the exact flag clear and every
    refresh re-ran the EvalFunc, plan P14.)"""
    with pytest.raises(TypeError):
        _Cond(float("nan"))
    cond = _Cond(0)
    with pytest.raises(TypeError):
        cond.status = float("nan")
    assert cond.status == 0
