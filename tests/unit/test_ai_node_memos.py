"""The EvalFunc memo, the preprocessor arity cache and the SelectTarget init
latch live in the node's row (native App layer Stage 5c Task 4; spec
docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
R8, R14; plan rulings P14, PF3, PF10).

The memo is `(EvalFunc address, an int64 status vector, an int64 status)`,
the arity cache `(instance address, interned method id, arity)`: a Python
side slot (`<name>_keep`) holds the function / instance strongly, so its
address cannot be reused while the entry lives, and a native hit is
address-equal plus key-equal with no Python run. `_evalfn_cache` and
`_preprocess_arity_cache` are views of the row: a read returns
`(fn, key tuple, status)` / `(inst, method str, arity)` or raises
AttributeError; a write takes the whole tuple, and a key that is not all
exact ints within int64 stores no entry (P14).

The SelectTarget gate (R14) reads the instance's class flag
(`ain_pre_inst_damage_event`): 0, the type answers DamageEvent with nothing
callable and no dynamic attribute hook, nothing is read; 1, the type defines
DamageEvent as a plain function, the gate runs until the init sentinel reads
true and then latches (`ain_select_latched`) until the instance is replaced;
2, the type's attributes come from a `__getattr__` / `__getattribute__`
override (the engine's `_AIScriptInstance`), so the walk asks Python every
visit, as the retired walker oracle did (Task 3 review i1).

Two walker-vs-walker comparisons that pinned no concrete value are held to
the value both walkers agreed on when it was recorded (native App layer
Stage 7c, spec §10.3 step 3;
``tests/fixtures/ai_walk_vectors/test_ai_node_memos/``).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import inspect
import sys
import weakref

import pytest

import _dauntless_host as _h

import App
from engine.appc import ai_driver
from engine.appc import native_combat
from engine.appc.ai import (ConditionalAI, PreprocessingAI,
                            PreprocessingAI_Create, TGCondition,
                            _AIScriptInstance)
from engine.appc.ai_driver import US_ACTIVE, US_DORMANT
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
from tests.helpers import ai_walk_vectors as awv
from tests.helpers import ai_fields
from tests.helpers import glue_observers
from tests.helpers import ship_members


def slot(o) -> int:
    return handle_of(o)


def read(o, key):
    return _h.combat_dump(slot(o))[key]


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)
    yield
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)


# ── the EvalFunc memo (R8) ───────────────────────────────────────────────────

class _Counted:
    """An EvalFunc that counts its calls. It exposes a pure function's
    ``__code__`` and ``__globals__``, so ``_memoisable_evalfunc`` admits it
    (a closure over a counter would be declined)."""

    def __init__(self, answer=US_ACTIVE):
        self.calls = 0
        self.answer = answer
        self.args = []

    @staticmethod
    def _pure(*statuses):
        return 1

    @property
    def __code__(self):
        return self._pure.__code__

    @property
    def __globals__(self):
        return self._pure.__globals__

    def __call__(self, *statuses):
        self.calls += 1
        self.args.append(statuses)
        return self.answer


def _cond(status):
    c = TGCondition()
    ai_fields.set(c, "_status", status)
    return c


def _conditional(conds, fn):
    ai = ConditionalAI()
    for c in conds:
        ai.AddCondition(c)
    ai.SetEvaluationFunction(fn)
    return ai


def _refresh(ai):
    ai_driver._refresh_conditional_status(ai)


def test_the_counted_evalfunc_is_memoisable():
    assert ai_driver._memoisable_evalfunc(_Counted())


def test_a_memo_hit_calls_the_evalfunc_once():
    f = _Counted()
    c = _conditional([_cond(1)], f)
    for _ in range(5):
        _refresh(c)
    assert f.calls == 1
    assert ai_fields.attr(c, "_status") == US_ACTIVE


def test_a_native_memo_hit_runs_no_python():
    f = _Counted()
    c = _conditional([_cond(1), _cond(0)], f)
    _refresh(c)
    assert f.calls == 1
    calls = []

    def prof(frame, event, arg):
        if event == "call":
            calls.append(frame.f_code.co_name)
    binding, g = ai_driver._aitree_refresh_conditional, ai_driver._GLOBALS
    sys.setprofile(prof)
    try:
        for _ in range(4):
            binding(c, g)
    finally:
        sys.setprofile(None)
    assert calls == [] and f.calls == 1, calls


def _modules_called(fn):
    """The modules of every Python frame entered while `fn()` runs."""
    mods = []

    def prof(frame, event, arg):
        if event == "call":
            mods.append(frame.f_globals.get("__name__"))
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return mods


def test_native_misses_write_the_rows_without_the_descriptors():
    """A native miss writes the row itself (the descriptors' rule, in C):
    no frame of native_combat runs, only the EvalFunc / the probe."""
    f = _Counted()
    t = _cond(1)
    c = _conditional([t], f)
    _refresh(c)                                 # the verdict is taken
    ai_fields.set(t, "_status", 0)
    binding, g = ai_driver._aitree_refresh_conditional, ai_driver._GLOBALS
    mods = _modules_called(lambda: binding(c, g))
    assert f.calls == 2 and ai_fields.attr(c, "_evalfn_cache")[1] == (0,)
    assert "engine.appc.native_combat" not in mods, mods
    pre = _bare_pre()
    ai_driver.tick_ai(pre, 0.0)
    pre.SetPreprocessingMethod(_Inst(), "Other")
    mods = _modules_called(lambda: ai_driver.tick_ai(pre, 1.0))
    assert ai_fields.attr(pre, "_preprocess_arity_cache")[1:] == ("Other", 0)
    assert "inspect" in mods
    assert "engine.appc.native_combat" not in mods, mods


def _memo_entries_run():
    """The EvalFunc memo's entries over a status sequence: (EvalFunc calls,
    each refresh's memo key and result). Exact ints only: a bool status
    (P14's no-entry today) becomes ``int(True)`` in Stage 7c by design
    (spec §9 trap 4, §11.1), so it stays out of this recorded sequence; its
    behaviour is pinned by unit tests (test_a_non_int_key_stores_no_entry,
    and Stage 7c Task 3's)."""
    f = _Counted()
    t, u = _cond(1), _cond(2)
    c = _conditional([t, u], f)
    views = []
    for status in (1, 0, 0, 5):
        ai_fields.set(t, "_status", status)
        _refresh(c)
        views.append(ai_fields.attr(c, "_evalfn_cache", None))
    return f.calls, [None if v is None else v[1:] for v in views]


def test_both_walkers_keep_the_same_entries():
    """The native walk writes the row in C: the sequence leaves the entries
    the oracle's views left (its recorded value vector, Stage 7c)."""
    native = _memo_entries_run()
    assert native[1][1] == native[1][2] == ((0, 2), US_ACTIVE)
    awv.value_case(native)


def test_a_new_evalfunc_misses():
    f, g = _Counted(), _Counted(US_DORMANT)
    c = _conditional([_cond(1)], f)
    _refresh(c)
    _refresh(c)
    c.SetEvaluationFunction(g)
    _refresh(c)
    _refresh(c)
    assert (f.calls, g.calls) == (1, 1)
    assert ai_fields.attr(c, "_status") == US_DORMANT


def test_a_changed_status_misses():
    f = _Counted()
    t = _cond(1)
    c = _conditional([t], f)
    _refresh(c)
    ai_fields.set(t, "_status", 0)
    _refresh(c)
    _refresh(c)
    assert f.calls == 2
    assert ai_fields.attr(c, "_evalfn_cache")[1] == (0,)


def test_the_view_reads_back_fn_key_status():
    f = _Counted()
    c = _conditional([_cond(1), _cond(-7)], f)
    with pytest.raises(AttributeError):
        ai_fields.attr(c, "_evalfn_cache")
    _refresh(c)
    view = ai_fields.attr(c, "_evalfn_cache")
    assert view == (f, (1, -7), US_ACTIVE)
    assert view[0] is f and type(view[1]) is tuple and type(view[2]) is int
    assert read(c, "ain_memo_set") == 1
    assert read(c, "ain_memo_fn_addr") == id(f)
    assert read(c, "ain_memo_key") == [1, -7]
    assert read(c, "ain_memo_status") == US_ACTIVE
    assert "_evalfn_cache" not in c.__dict__            # owned-guard: the row owns it
    assert c.__dict__["_evalfn_cache_keep"] is f


def test_a_bool_status_is_its_int_in_the_key():
    """Stage 7c Task 3 (spec §9 trap 4, §11.1; the Task 1 ruling I2): a
    condition's `_status` is OwnedScalar(int), so a bool stores int(True)
    and the key holds the int: P14's "a bool status writes no memo" is
    gone by design. The status reads 1 and the entry is kept."""
    f = _Counted()
    t = _cond(0)
    c = _conditional([t], f)
    _refresh(c)
    ai_fields.set(t, "_status", True)
    assert ai_fields.attr(t, "_status") == 1 and type(ai_fields.attr(t, "_status")) is int
    _refresh(c)
    assert f.calls == 2 and f.args[-1] == (1,)
    assert type(f.args[-1][0]) is int
    assert ai_fields.attr(c, "_evalfn_cache")[1] == (1,)
    assert read(c, "ain_memo_set") == 1
    _refresh(c)
    assert f.calls == 2                         # a hit on (1,)


@pytest.mark.parametrize("value", [1.5, 2 ** 70])
def test_a_status_the_row_cannot_hold_is_refused(value):
    """A status int() would lose (a fraction, past int64) is refused at the
    write (TypeError, counted), so no key can hold it: the memo is
    untouched."""
    f = _Counted()
    t = _cond(0)
    c = _conditional([t], f)
    _refresh(c)
    with pytest.raises(TypeError):
        ai_fields.set(t, "_status", value)
    assert ai_fields.attr(t, "_status") == 0
    _refresh(c)
    assert f.calls == 1 and ai_fields.attr(c, "_evalfn_cache")[1] == (0,)


def test_a_status_the_row_cannot_hold_stores_no_entry():
    # _eval_conditional itself: the refresh would then refuse the status
    # as `_status` (an owned int64), after the memo write.
    f = _Counted(2 ** 70)
    c = _conditional([_cond(1)], f)
    assert ai_driver._eval_conditional(c, f, [1]) == 2 ** 70
    assert ai_driver._eval_conditional(c, f, [1]) == 2 ** 70
    assert f.calls == 2
    with pytest.raises(AttributeError):
        ai_fields.attr(c, "_evalfn_cache")
    assert read(c, "ain_memo_set") == 0


def test_the_memo_keeps_its_function_alive():
    f, other = _Counted(), _Counted(US_DORMANT)
    c = _conditional([_cond(1)], f)
    _refresh(c)
    r = weakref.ref(f)
    c.SetEvaluationFunction(other)
    # Only the memo's keep can hold f (the verdict is the row's address
    # since Stage 9+10 Task B3, and holds nothing).
    assert "_evalfn_memoisable" not in c.__dict__
    del f
    gc.collect()
    assert r() is not None and c.__dict__["_evalfn_cache_keep"] is r()
    _refresh(c)
    gc.collect()
    assert r() is None
    assert ai_fields.attr(c, "_evalfn_cache")[0] is other


def test_a_memo_write_must_be_a_triple():
    c = ConditionalAI()
    with pytest.raises(TypeError):
        ai_fields.set(c, "_evalfn_cache", (1, 2))
    with pytest.raises(TypeError):
        ai_fields.set(c, "_evalfn_cache", None)
    with pytest.raises(AttributeError):
        ai_fields.attr(c, "_evalfn_cache")


def test_a_memo_written_before_configure_is_the_records_at_once():
    """C runtime phase 2 Task 17: the record exists from the C __init__, so
    a memo written before configure() is in it at once, its keep beside
    it."""
    native_combat._unconfigure()
    f = _Counted()
    c = ConditionalAI()
    ai_fields.set(c, "_evalfn_cache", (f, (3, 4), US_ACTIVE))
    assert "_evalfn_cache" not in c.__dict__  # owned-guard: a member
    native_combat.configure({})
    assert read(c, "ain_memo_key") == [3, 4]
    assert ai_fields.attr(c, "_evalfn_cache") == (f, (3, 4), US_ACTIVE)
    assert c.__dict__["_evalfn_cache_keep"] is f


def test_forget_rows_keeps_the_memo():
    """The record survives the per-test reset (Task 17): the memo too."""
    f = _Counted()
    c = ConditionalAI()
    ai_fields.set(c, "_evalfn_cache", (f, (1,), US_DORMANT))
    native_combat.forget_rows()
    assert "_evalfn_cache" not in c.__dict__  # owned-guard: a member
    assert c.__dict__["_evalfn_cache_keep"] is f
    assert ai_fields.attr(c, "_evalfn_cache") == (f, (1,), US_DORMANT)


def _module_eval(*statuses):
    return US_ACTIVE


def test_a_pickle_carries_the_memo_not_its_keep():                  # R13
    import pickle
    c = ConditionalAI()
    ai_fields.set(c, "_evalfn_cache", (_module_eval, (1, 2), US_ACTIVE))
    pre = PreprocessingAI()
    ai_fields.set(pre, "_preprocess_arity_cache", (_module_eval, "Update", 1))
    c2 = pickle.loads(pickle.dumps(c))
    assert ai_fields.attr(c2, "_evalfn_cache") == (_module_eval, (1, 2), US_ACTIVE)
    assert slot(c2) != slot(c) and read(c2, "ain_memo_key") == [1, 2]
    assert c2.__dict__["_evalfn_cache_keep"] is _module_eval
    pre2 = pickle.loads(pickle.dumps(pre))
    assert ai_fields.attr(pre2, "_preprocess_arity_cache") == (_module_eval, "Update", 1)
    assert read(pre2, "ain_arity_set") == 1
    bare = pickle.loads(pickle.dumps(ConditionalAI()))
    with pytest.raises(AttributeError):
        ai_fields.attr(bare, "_evalfn_cache")


# ── the arity cache (R8) ─────────────────────────────────────────────────────

class _Inst:
    def Update(self, dt):
        return 0

    def Other(self):
        return 0


def _counting_signature(monkeypatch):
    real = inspect.signature
    seen = []

    def sig(fn, *a, **k):
        seen.append(fn)
        return real(fn, *a, **k)
    monkeypatch.setattr(inspect, "signature", sig)
    return seen


def _bare_pre(inst=None, method="Update"):
    pre = PreprocessingAI()
    pre.SetPreprocessingMethod(inst if inst is not None else _Inst(), method)
    return pre


def test_arity_hit_after_one_probe(monkeypatch):
    pre = _bare_pre()
    seen = _counting_signature(monkeypatch)
    for t in range(5):
        ai_driver.tick_ai(pre, float(t))
    assert len(seen) == 1
    view = ai_fields.attr(pre, "_preprocess_arity_cache")
    assert view == (pre._preprocessing_instance, "Update", 1)
    assert view[0] is pre._preprocessing_instance
    assert read(pre, "ain_arity_set") == 1
    assert read(pre, "ain_arity_inst_addr") == id(pre._preprocessing_instance)
    assert read(pre, "ain_arity_method_id") == read(pre, "ain_pre_method_id")
    assert read(pre, "ain_arity") == 1
    assert "_preprocess_arity_cache" not in pre.__dict__  # owned-guard: the owned invariant


def test_arity_misses_on_a_new_instance_or_method(monkeypatch):
    pre = _bare_pre()
    seen = _counting_signature(monkeypatch)
    ai_driver.tick_ai(pre, 0.0)
    ai_driver.tick_ai(pre, 1.0)
    pre.SetPreprocessingMethod(_Inst(), "Update")
    ai_driver.tick_ai(pre, 2.0)
    ai_driver.tick_ai(pre, 3.0)
    assert len(seen) == 2
    ai_fields.set(pre, "_preprocessing_method", "Other")
    ai_driver.tick_ai(pre, 4.0)
    ai_driver.tick_ai(pre, 5.0)
    assert len(seen) == 3
    assert ai_fields.attr(pre, "_preprocess_arity_cache")[1:] == ("Other", 0)


class _RebindProbe:
    """SelectTarget-shaped by class, with a 1-arg Update and a 0-arg
    Other; records each call."""

    def __init__(self):
        self.seen = []

    def DamageEvent(self, evt):
        return None

    def Update(self, dt=None):
        self.seen.append(("Update", dt))
        return 0

    def Other(self):
        self.seen.append(("Other",))
        return 0


def test_a_method_rebound_mid_visit_misses_the_arity_cache(monkeypatch):
    """The visit's `method` is read before the SelectTarget gate, and the
    gate runs Python (the init) that may rebind `_preprocessing_method`.
    The arity test compares the cache with the LOCAL method, as the oracle
    did, never with the mirrored one: here the cache holds "Other" (arity
    0), the visit's method is "Update", and the init rebinds the node back
    to "Other" mid-visit. The walk misses, probes Update and calls it with
    its deadline (fix round 1 of Task 4, review Important)."""
    pre = PreprocessingAI()
    inst = _RebindProbe()
    pre.SetPreprocessingMethod(inst, "Other")
    armed = []

    def ensure(i, _body):
        if armed:
            ai_fields.set(pre, "_preprocessing_method", "Other")
    # the walk calls the C body directly (Ruling OVR-1): its stand-in is
    # the TEST-ONLY observer
    glue_observers.observe_select(ensure)
    ai_driver.tick_ai(pre, 0.0)
    ai_fields.set(pre, "_preprocessing_method", "Update")
    armed.append(True)
    ai_driver.tick_ai(pre, 1.0)
    assert inst.seen == [("Other",), ("Update", 2.0)]


def test_the_arity_cache_keeps_its_instance_alive():
    pre = _bare_pre()
    ai_driver.tick_ai(pre, 0.0)
    r = weakref.ref(pre._preprocessing_instance)
    pre.SetPreprocessingMethod(_Inst(), "Update")
    gc.collect()
    assert r() is not None
    assert pre.__dict__["_preprocess_arity_cache_keep"] is r()
    ai_driver.tick_ai(pre, 1.0)
    gc.collect()
    assert r() is None


def test_an_arity_write_must_be_a_triple():
    pre = PreprocessingAI()
    with pytest.raises(TypeError):
        ai_fields.set(pre, "_preprocess_arity_cache", ("x",))
    with pytest.raises(AttributeError):
        ai_fields.attr(pre, "_preprocess_arity_cache")


def test_a_method_that_is_not_a_str_stores_no_arity_entry():
    pre = PreprocessingAI()
    ai_fields.set(pre, "_preprocess_arity_cache", (_Inst(), 5, 0))
    with pytest.raises(AttributeError):
        ai_fields.attr(pre, "_preprocess_arity_cache")
    assert read(pre, "ain_arity_set") == 0


def test_forget_rows_keeps_the_arity_cache():
    pre = PreprocessingAI()
    inst = _Inst()
    ai_fields.set(pre, "_preprocess_arity_cache", (inst, "Update", 1))
    native_combat.forget_rows()
    assert ai_fields.attr(pre, "_preprocess_arity_cache") == (inst, "Update", 1)
    assert pre.__dict__["_preprocess_arity_cache_keep"] is inst


# ── the SelectTarget latch (R14) ─────────────────────────────────────────────

def _ship_in_set():
    pSet = App.SetClass_Create()
    pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ship = ShipClass()
    ship_members.put(ship, _hull=HullSubsystem("H"))
    ship.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(ship, "Ours")
    return ship


class _SelectLike:
    def DamageEvent(self, evt):
        return None

    def Update(self, dt=0):
        return 0


class _NoDamageEvent:
    def Update(self, dt=0):
        return 0


def _select_pre(inst):
    pre = PreprocessingAI_Create(_ship_in_set(), "Select")
    pre.SetPreprocessingMethod(inst, "Update")
    return pre


def _spy_ensure(monkeypatch):
    """The walk's calls of the C body (Ruling OVR-1: through its TEST-ONLY
    observer, never a patch of the ai_driver name), each run."""
    calls = []

    def ensure(inst, body):
        calls.append(inst)
        return body(inst)
    glue_observers.observe_select(ensure)
    return calls


def test_the_class_flag_is_three_way():
    class Dyn(_SelectLike):
        def __getattr__(self, name):
            raise AttributeError(name)

    class Getattribute(_NoDamageEvent):
        def __getattribute__(self, name):
            return object.__getattribute__(self, name)

    class Static(_NoDamageEvent):
        DamageEvent = staticmethod(lambda evt: None)

    class NotCallable(_NoDamageEvent):
        DamageEvent = None

    class CallableObject(_NoDamageEvent):
        DamageEvent = _Counted()

    pre = PreprocessingAI()
    for inst, flag in ((_SelectLike(), 1), (_NoDamageEvent(), 0),
                       (Dyn(), 2), (Getattribute(), 2), (Static(), 2),
                       (NotCallable(), 0), (CallableObject(), 1),
                       (_AIScriptInstance(pre), 2)):
        ai_fields.set(pre, "_preprocessing_instance", inst)
        assert read(pre, "ain_pre_inst_damage_event") == flag, type(inst)


def test_select_target_is_never_asked_without_damage_event(monkeypatch):
    calls = _spy_ensure(monkeypatch)
    pre = _select_pre(_NoDamageEvent())
    for t in range(5):
        ai_driver.tick_ai(pre, float(t))
    assert calls == []
    assert read(pre, "ain_select_latched") == 0


def test_select_target_latches_after_init_and_clears_on_a_new_instance(
        monkeypatch):
    calls = _spy_ensure(monkeypatch)
    inst = _SelectLike()
    pre = _select_pre(inst)
    for t in range(5):
        ai_driver.tick_ai(pre, float(t))
    assert len(calls) == 1 and inst._dauntless_codeaiset_done is True
    assert read(pre, "ain_select_latched") == 1
    pre.SetPreprocessingMethod(_SelectLike(), "Update")
    assert read(pre, "ain_select_latched") == 0
    ai_driver.tick_ai(pre, 9.0)
    assert len(calls) == 2


def test_a_latched_node_reads_nothing(monkeypatch):
    """The latch trusts R14 (the sentinel is only ever set): once latched,
    the walk neither reads the sentinel nor calls the init, so clearing the
    sentinel behind its back is not seen. Only a new instance (any
    `_preprocessing_instance` write) clears the latch."""
    calls = _spy_ensure(monkeypatch)
    inst = _SelectLike()
    pre = _select_pre(inst)
    for t in range(3):
        ai_driver.tick_ai(pre, float(t))
    assert read(pre, "ain_select_latched") == 1
    inst._dauntless_codeaiset_done = False
    for t in range(3, 6):
        ai_driver.tick_ai(pre, float(t))
    assert len(calls) == 1
    ai_fields.set(pre, "_preprocessing_instance", inst)
    ai_driver.tick_ai(pre, 7.0)
    assert len(calls) == 2


def test_an_instance_level_damage_event_is_not_seen(monkeypatch):  # R14
    calls = _spy_ensure(monkeypatch)
    inst = _NoDamageEvent()
    inst.DamageEvent = lambda *a: None
    pre = _select_pre(inst)
    ai_driver.tick_ai(pre, 0.0)
    assert calls == []


def _script_instance_run(monkeypatch, n):
    """A PreprocessingAI whose instance is the engine's `_AIScriptInstance`,
    reached through GetPreprocessingInstance's lazy fallback: its catch-all
    `__getattr__` answers DamageEvent (callable) and pCodeAI (not None),
    so the gate passes every visit and the init returns early (no ship from
    the stub pCodeAI), never setting the sentinel."""
    calls = []
    glue_observers.observe_select(lambda inst, _body: calls.append(inst))
    pre = PreprocessingAI_Create(_ship_in_set(), "Lazy")
    inst = pre.GetPreprocessingInstance()
    assert type(inst) is _AIScriptInstance
    ai_fields.set(pre, "_preprocessing_method", "Update")
    statuses = []
    for t in range(n):
        statuses.append(ai_driver.tick_ai(pre, float(t)))
    return pre, calls, statuses


def test_a_script_instance_asks_python_every_visit_in_both_walkers(
        monkeypatch):                                         # review i1
    """The walk asks Python every visit, as the oracle did: the calls and
    the statuses are held to the value both walkers agreed on (Stage 7c)."""
    pre, calls, statuses = _script_instance_run(monkeypatch, 5)
    assert read(pre, "ain_pre_inst_damage_event") == 2
    assert len(calls) == 5
    assert read(pre, "ain_select_latched") == 0
    awv.value_case((len(calls), statuses))


def test_a_stock_select_target_gets_the_class_flag_and_latches(monkeypatch):
    """The SDK's SelectTarget, built and bound as the SDK builds it
    (`SetPreprocessingMethod(SelectTarget(group), "Update")`, which swaps in
    the engine's optimized subclass): its class defines DamageEvent as a
    plain function and answers attributes the plain way, so its flag is 1
    (not 2, ask Python), and the walk latches once its init has run."""
    import AI.Preprocessors as pp
    from engine.appc.objects import ObjectGroup
    from engine.appc.ships import ShipClass_Create
    calls = _spy_ensure(monkeypatch)
    pSet = App.SetClass_Create()
    pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ours = ShipClass_Create("Ours")
    ours.SetName("Ours")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    ours.SetHull(hull)
    pSet.AddObjectToSet(ours, "Ours")
    group = ObjectGroup()
    group.AddName("Foe")
    node = PreprocessingAI_Create(ours, "Select")
    node.SetPreprocessingMethod(pp.SelectTarget(group), "Update")
    bound = node.GetPreprocessingInstance()
    assert isinstance(bound, pp.SelectTarget)
    assert read(node, "ain_pre_inst_damage_event") == 1
    assert read(node, "ain_pre_inst_addr") == id(bound)
    for t in range(4):
        ai_driver.tick_ai(node, float(t))
    assert bound._dauntless_codeaiset_done is True
    assert len(calls) == 1
    assert read(node, "ain_select_latched") == 1
