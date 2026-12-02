"""The stock gate and the counters for the native stock
preprocessors (phase 6 AI part 2; spec 2026-11-05-phase6-engine-stages-native-
design.md section 5).

A native AvoidObstacles / SelectTarget / FireScript path replaces the SDK
Python body only for an instance the SDK would have run UNCHANGED. "Stock"
(the Global Constraints of the plan) means, and this module decides:

* the SDK class of the instance is the SDK's class from the stock
  ``AI/Preprocessors`` module: the retail ``.pyc`` in the install, as listed
  by ``engine.stock_scripts`` (resolved at use; the game never reads the SDK);
* each method the native code replaces or would call is a function defined in
  that file (``__code__.co_filename`` and ``__qualname__``), or one of our own
  wrappers of such a function (``_dauntless_wraps``: the sensor gate's);
* neither the class chain nor the instance ``__dict__`` shadows one.

Anything else runs the SDK Python for that call. That fallback is permanent: it
is the mod path. The three entry points (FireScript's ``Update``, Stage 5b;
SelectTarget's ``GetTargetRating`` and AvoidObstacles' ``TestCourseOverride``,
C runtime phase 2 Task 18) are C callables in the host (namespaces
``fireupd``, fire_script_bindings.cc, and ``ppentry``,
preprocessor_entry_bindings.cc) that ask this module's rule on a memo miss. These checks are about SDK code [SDK-forced: the native code
stands in for an SDK body, so it may only while that body is the stock one].

The App methods the native code reproduces (GetWorldLocation, GetRadius,
GetTarget, IsOn, ...) are NOT checked (native App layer Stage 4b, spec
2026-11-15-native-app-stage4b-store-getters-design.md §2.5; programme §3.2,
our design, the Appc contract): the native readers read the engine's state,
and a Python override or patch of an App method does not steer them. The
one body only some classes have (GetPredictedPosition, ShipClass's) is read
natively for an instance of ShipClass, by what its class IS, never a
per-call override check. The engine's own overrides of the methods the
readers reproduce are pinned by a class scan
(tests/unit/test_stage3e_class_facts.py), not checked at run time.

One rule the checks keep: an engine subclass's override of a hot method
(marked ``_dauntless_native_entry = True``) is never accepted by itself. It
shadows the SDK method, so the check looks the name up on the SDK BASE class
instead: a mod patching ``AI.Preprocessors.AvoidObstacles.TestCourseOverride``
must not be hidden by it.

How the decision is made and kept (the model as shipped):

* PYTHON decides. ``preprocessor_is_stock`` is the only place the rule is
  written; it runs once per class VERSION.
* C++ memoises. The host remembers the class verdict keyed on the type's
  version tag (``stockmemo`` in native/src/host/ai_memo_bindings.cc), which
  CPython renews on any attribute change of the type or of a base, and answers
  the next call itself, instance ``__dict__`` check included. The SDK
  environment a native body reads (the SDK module's App, math and
  builtins) is memoised on module-dict and type tags (``surfacememo``,
  ``ai_optimized._memo_answer``). An unkeyable type is decided in Python
  every call.
* The memos exist only on Python 3.11 (they read CPython internals). Outside
  3.11, or when the startup self-test finds a tag that does not move, they are
  off (``_dauntless_host.ai_memo_status()``) and every gate is decided in
  Python every call: slower, still exact.

Accepted blind spots (the memo keys on type tags; none of these move one, and
none is checked; only the A/B test and the goldens would see them):

* reassigning a function's ``__code__``, ``__defaults__`` or
  ``_dauntless_wraps`` in place;
* module-level SDK helpers (the stock rule covers methods; a mod replacing a
  helper the native code reimplements is ignored);
* ``_FIRE_SURFACE`` mutated in place, and a ``__builtins__`` that is not a
  dict;
* the native code mirrors the SDK loader's AST transforms (``has_key`` ->
  ``__contains__``, the ``__import__`` lambda): a new transform touching
  these bodies would diverge silently.

``_force_python`` is the one switch left, and it is TEST-ONLY: the A/B
harness (tests/helpers/native_ai_ab.py) sets it in a child process so the
same seeded scene runs the SDK Python for comparison.

Counters: ``note`` / ``stats`` feed the ``ai native:`` line of the profiler
report.
"""

import os
import sys
import types
import weakref

from engine import stock_scripts

KINDS = ("avoid", "select", "fire")

#: TEST-ONLY. True sends every gate to the SDK Python (the A/B harness's
#: Python side); it is read before the host memo, so nothing remembered
#: answers over it.
_force_python = False


# ── The stock file ───────────────────────────────────────────────────────────

_GONE = object()
_MAX_UNWRAP = 8

#: [the stock AI/Preprocessors path it was resolved from, that path normalised]
_sdk_file_cache = [None, None]
#: co_filename -> whether it is the stock file (cleared when the root moves)
_filename_verdicts: dict = {}


def _stock_file() -> str:
    sf = stock_scripts.find("AI/Preprocessors")
    path = str(sf.path) if sf is not None else ""
    if _sdk_file_cache[0] != path:
        _sdk_file_cache[0] = path
        _sdk_file_cache[1] = (os.path.normcase(os.path.realpath(path))
                              if path else None)
        _filename_verdicts.clear()
    return _sdk_file_cache[1]


def _is_stock_file(co_filename: str) -> bool:
    stock = _stock_file()
    verdict = _filename_verdicts.get(co_filename)
    if verdict is None:
        verdict = os.path.normcase(os.path.realpath(co_filename)) == stock
        _filename_verdicts[co_filename] = verdict
    return verdict


#: The one file whose wrappers may carry ``_dauntless_wraps``: the sensor gate
#: (found from this package's own path, never a typed-in string).
_GATE_FILE = os.path.normcase(os.path.realpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "ai_sensor_gate.py")))


def _is_ours(wrapper) -> bool:
    """`wrapper` is a function defined in engine/appc/ai_sensor_gate.py. A
    ``_dauntless_wraps`` attribute on anything else is just an attribute."""
    return (isinstance(wrapper, types.FunctionType) and os.path.normcase(
        os.path.realpath(wrapper.__code__.co_filename)) == _GATE_FILE)


def _unwrap(fn):
    """`fn` with every ``_dauntless_wraps`` link followed, but only links on
    OUR wrappers (`_is_ours`). None for a foreign link, a non-function, or a
    cycle.

    A wrapper from the gate file therefore counts as stock. That is safe
    because the native FireScript Update (fire_script_bindings.cc
    ``fire::target_visible``, Stage 5b B7) reimplements ``TargetVisible`` only
    for THE gate (by identity) and the SDK's own stub (no
    ``_dauntless_wraps`` link); any other wrapper, one from the gate file
    included, is called."""
    for _ in range(_MAX_UNWRAP):
        if not isinstance(fn, types.FunctionType):
            return None
        inner = fn.__dict__.get("_dauntless_wraps")
        if inner is None:
            return fn
        if not _is_ours(fn):
            return None
        fn = inner
    return None


def _stock_module():
    """The imported ``AI.Preprocessors`` module, if its file is the stock one."""
    mod = sys.modules.get("AI.Preprocessors")
    # The SDK loader (_SDKFinder) sets no __file__, only the spec's origin.
    path = getattr(mod, "__file__", None) or getattr(
        getattr(mod, "__spec__", None), "origin", None)
    if isinstance(path, str) and os.path.normcase(
            os.path.realpath(path)) == _stock_file():
        return mod
    return None


def _stock_candidate(mod, qualname):
    """What the stock module holds under `qualname` today, our wrappers
    unwrapped (the function a stock instance would run, or its replacement)."""
    obj = mod
    for part in qualname.split("."):
        table = getattr(obj, "__dict__", None)
        obj = table.get(part) if table is not None else None
        if obj is None:
            return None
    return _unwrap(obj)


def is_stock_sdk_function(fn, qualname: str) -> bool:
    """`fn`, after unwrapping OUR ``_dauntless_wraps`` links, is a function of
    the stock ``AI/Preprocessors`` module named `qualname`: its code is from
    that file (the install's lifted ``.pyc``), its globals ARE the stock module's dict, it closes over
    nothing and its defaults equal the module's own."""
    fn = _unwrap(fn)
    if fn is None or fn.__qualname__ != qualname or \
            not _is_stock_file(fn.__code__.co_filename):
        return False
    mod = _stock_module()
    if mod is None or fn.__globals__ is not mod.__dict__ \
            or fn.__closure__ is not None:
        return False
    want = _stock_candidate(mod, qualname)
    return want is not None and fn.__defaults__ == want.__defaults__


# ── preprocessor_is_stock ────────────────────────────────────────────────────

def _sdk_base(cls, sdk_class_name):
    """The SDK class in `cls`'s MRO called `sdk_class_name`, or None."""
    for klass in cls.__mro__:
        if klass.__name__ == sdk_class_name:
            return klass
    return None


#: type -> {(sdk_class_name, methods): [base, marked, resolved, verdict]}.
#: Weak in the type, so a throwaway subclass is not kept alive by its verdict.
_pp_cache = weakref.WeakKeyDictionary()


def _resolve_pp(cls, base, methods, marked):
    """The functions the verdict is decided from: each method as the type
    resolves it, then, only for the marked engine overrides, as the SDK base
    does."""
    out = [getattr(cls, n, _GONE) for n in methods]
    for i in marked:
        out.append(getattr(base, methods[i], _GONE))
    return out


def _marked_indexes(methods, resolved):
    """The indexes in `methods` whose resolved function is an engine override
    marked ``_dauntless_native_entry`` (checked on the SDK base instead)."""
    return tuple(i for i, fn in enumerate(resolved[:len(methods)])
                 if getattr(fn, "_dauntless_native_entry", False))


def _verdict_pp(base, methods, marked, resolved) -> bool:
    n = len(methods)
    extra = dict(zip(marked, resolved[n:]))
    for i, name in enumerate(methods):
        fn = extra[i] if i in extra else resolved[i]
        if fn is _GONE:
            return False
        if not is_stock_sdk_function(fn, "%s.%s" % (base.__name__, name)):
            return False
    return True


def _build_pp(cls, sdk_class_name, methods):
    base = _sdk_base(cls, sdk_class_name)
    if base is None:
        return [None, (), None, False]
    first = [getattr(cls, n, _GONE) for n in methods]
    marked = _marked_indexes(methods, first)
    resolved = _resolve_pp(cls, base, methods, marked)
    return [base, marked, resolved,
            _verdict_pp(base, methods, marked, resolved)]


#: The host's memo of the class verdict (native/src/host/ai_memo_bindings.cc,
#: `stockmemo`): (check, tag, remember), () without the host. Looked up on
#: first use (the host is not importable when this module is).
_MEMO = [None]


def _memo():
    memo = _MEMO[0]
    if memo is None:
        try:
            import _dauntless_host as h
            memo = (h.ai_stock_check, h.ai_stock_tag, h.ai_stock_remember)
        except (ImportError, AttributeError):
            memo = ()
        _MEMO[0] = memo
    return memo


def preprocessor_is_stock(inst, sdk_class_name: str,
                          methods: tuple) -> bool:
    """`inst` is the SDK's `sdk_class_name` running unchanged for each of
    `methods` (the module docstring).

    The class verdict below is decided once per class VERSION: the host
    remembers it keyed by the type's version tag, which CPython renews on any
    attribute change of the type or of any base, and answers the next call
    itself -- the instance-dict half included -- until the tag moves. A type
    the host cannot key (no valid tag, another metaclass) is decided here
    every call. This function stays the only place the rule is written."""
    if _force_python:
        return False
    memo = _MEMO[0]
    if memo is None:
        memo = _memo()
    tag = 0
    if memo:
        known = memo[0](inst, sdk_class_name, methods)
        if known is not None:
            return known
        tag = memo[1](type(inst))            # read before deciding
    cls = type(inst)
    per_cls = _pp_cache.get(cls)
    if per_cls is None:
        per_cls = _pp_cache[cls] = {}
    key = (sdk_class_name, methods)
    entry = per_cls.get(key)
    if entry is None:
        entry = per_cls[key] = _build_pp(cls, sdk_class_name, methods)
    elif entry[0] is not None:
        resolved = _resolve_pp(cls, entry[0], methods, entry[1])
        if resolved != entry[2]:            # something moved: decide again
            entry[:] = _build_pp(cls, sdk_class_name, methods)
    if tag:
        # Stored only if the type still has the tag read before deciding.
        memo[2](cls, sdk_class_name, methods, entry[3], tag)
    if not entry[3]:
        return False
    return inst.__dict__.keys().isdisjoint(methods)


# ── Counters ─────────────────────────────────────────────────────────────────

#: Why a CALL ran the SDK's code (note): the instance or the SDK
#: environment of its module is not stock ("not_stock"); or a value the
#: native code reads is not of a shape it reproduces ("no_mirror").
REASONS = ("not_stock", "no_mirror")

_counts: dict = {}


def reset_stats() -> None:
    _counts.clear()
    for kind in KINDS:
        _counts[kind] = {"native": 0, "python": 0, "reasons": {},
                         "counts": {}}


reset_stats()


def note(kind: str, path: str, reason: str = "") -> None:
    """Count one CALL of `kind`'s replaced method (avoid: TestCourseOverride;
    select: GetTargetRating; fire: Update) by the path it took: "native" only
    when the native code actually ran, "python" when the SDK's code ran
    instead, naming why (REASONS: the instance or its SDK environment is not
    stock, or the test-only flag forces the SDK -- "not_stock"; what the
    native code reads is not of a shape it reproduces -- "no_mirror").
    A call that returns before either (no ship, no set) is not counted."""
    c = _counts[kind]
    c[path] += 1
    if reason:
        r = c["reasons"]
        r[reason] = r.get(reason, 0) + 1


def count(kind: str, key: str, n: int = 1) -> None:
    """Add `n` to a result count of `kind`'s native calls (avoid: "avoided",
    the objects the native scans returned)."""
    r = _counts[kind]["counts"]
    r[key] = r.get(key, 0) + n


def stats() -> dict:
    """{kind: {"native": calls, "python": calls, "reasons": {reason: calls},
    "counts": {key: n}}} since the last reset (a copy); see note and
    count."""
    return {k: {"native": c["native"], "python": c["python"],
                "reasons": dict(c["reasons"]),
                "counts": dict(c["counts"])} for k, c in _counts.items()}
