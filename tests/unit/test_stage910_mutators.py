"""Native App layer Stage 9+10 Task B5: the AI tree mutators are single host
calls, and the BuilderAI activation is C.

Spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §5.2
B-construction and B-builder, §5.3 ("Builder: block order, kwargs, the error
capture"). Our design unless labelled.

* each mutator's owned-field write is ONE ``_dauntless_host`` call
  (``ai_add_child``, ``ai_set_contained``, ``ai_add_condition``,
  ``ai_set_script_instance``, ``ai_set_preprocessing``), making no other host
  call on a stock node with a row on the main thread;
* every result -- rows, attributes, ``__dict__`` keys, the child-list
  version, what a refused write raises -- equals the old Python bodies',
  frozen below as the ORACLE (``_Old``), on the C fast path and on every
  path the C hands to the descriptors (no row, off the main thread, a class
  with its own ``__setattr__`` or descriptor, a -2 member, None);
* ``aitree_activate_builder``, which the walk runs directly, does what the
  old body did: the Kahn order, the module lookup, the
  builder looked up per block at call time, the SDK call
  ``fn(ship, *dep_args, **kwargs)``, the error capture (messages included),
  ``gc_freeze.note_growth()`` by name, a BaseException propagating.
"""
from tests.helpers import main_thread
from tests.helpers import obj_ids  # noqa: E402
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import builtins
import itertools
import re
import sys
import types

import pytest

import _dauntless_host as _h

from engine.appc import ai
from engine.appc import ai_driver
from engine.appc import native_combat as nc
from engine.appc.ai import (
    BuilderAI, ConditionalAI, ConditionScript, PlainAI, PreprocessingAI,
    PriorityListAI, RandomAI, SequenceAI, TGCondition)
from engine.appc.ships import ShipClass
from engine.core import gc_freeze
from engine.core import ids
from tests.helpers import contract_vectors as cv
from tests.helpers import ai_fields

US_DONE = ai_driver.US_DONE


# ── The ORACLE: the old Python bodies, frozen at b5a32ad60 ──────────────────
# (The AddAI and AddCondition bodies left in Task 17 fix round 1, review
# Minor 2: they read the deleted descriptors; their scenarios are direct
# expected-value tests below.)

class _Old:
    @staticmethod
    def set_contained(self, ai_):
        ai_fields.set(self, "_contained_ai", ai_)

    @staticmethod
    def set_script_module(self, module_name):
        self._script_module = module_name
        try:
            mod = __import__("AI.PlainAI." + module_name, None, None,
                             [module_name])
            cls = getattr(mod, module_name, None)
            if cls is not None:
                ai_fields.set(self, "_script_instance", cls(self))
                return
        except (ImportError, AttributeError):
            pass
        ai_fields.set(self, "_script_instance", ai._AIScriptInstance(self))

    @staticmethod
    def set_pre(self, *args):
        def _normalize_method_name(name):
            if isinstance(name, str) and name.endswith("()"):
                return name[:-2]
            return name

        if len(args) == 1:
            ai_fields.set(self, "_preprocessing_method", _normalize_method_name(args[0]))
            ai_fields.set(self, "_preprocessing_instance", ai._AIScriptInstance(self))
        elif len(args) >= 2:
            from engine.appc.ai_optimized import optimized_version_of
            instance = optimized_version_of(args[0])
            ai_fields.set(self, "_preprocessing_instance", instance)
            ai_fields.set(self, "_preprocessing_method", _normalize_method_name(args[1]))
            try:
                instance.pCodeAI = self
            except (AttributeError, TypeError):
                pass
            code_ai_set = getattr(instance, "CodeAISet", None)
            if callable(code_ai_set):
                code_ai_set()

    @staticmethod
    def activate_builder(ai_):
        import sys
        try:
            block_names = list(ai_._blocks.keys())
            builder_funcs = dict(ai_._blocks)
            deps_by_block = {n: [] for n in block_names}
            for child, parent in ai_._dependencies:
                deps_by_block.setdefault(child, []).append(parent)
            dep_objects_by_block = {n: {} for n in block_names}
            for block, attr, value in ai_._dep_objects:
                dep_objects_by_block.setdefault(block, {})[attr] = value
            in_degree = {n: len(deps_by_block[n]) for n in block_names}
            queue = [n for n in block_names if in_degree[n] == 0]
            sorted_names = []
            while queue:
                n = queue.pop(0)
                sorted_names.append(n)
                for child in block_names:
                    if n in deps_by_block.get(child, ()):
                        in_degree[child] -= 1
                        if in_degree[child] == 0:
                            queue.append(child)
            if len(sorted_names) != len(block_names):
                unresolved = [n for n in block_names if n not in sorted_names]
                raise RuntimeError(
                    f"cyclic dependency in BuilderAI: {unresolved}")
            mod = sys.modules.get(ai_._module_name)
            if mod is None:
                mod = __import__(ai_._module_name)
            results = {}
            for name in sorted_names:
                func_name = builder_funcs[name]
                fn = getattr(mod, func_name, None)
                if fn is None:
                    raise AttributeError(
                        f"module {ai_._module_name!r} has no function "
                        f"{func_name!r}")
                dep_args = [results[d] for d in deps_by_block[name]]
                kwargs = dep_objects_by_block.get(name, {})
                results[name] = fn(ai_fields.attr(ai_, "_ship"), *dep_args, **kwargs)
            last = sorted_names[-1] if sorted_names else None
            last_result = results.get(last) if last else None
            if last_result is None:
                raise RuntimeError(
                    f"BuilderAI root block {last!r} returned None")
            ai_fields.set(ai_, "_contained_ai", last_result)
            ai_fields.set(ai_, "_activated", True)
            ai_driver.gc_freeze.note_growth()
        except Exception as e:
            ai_fields.set(ai_, "_activation_failed", True)
            ai_._activation_error = (type(e).__name__, str(e))
            ai_fields.set(ai_, "_status", US_DONE)


def _install_oracle(mp):
    mp.setattr(PreprocessingAI, "SetContainedAI", _Old.set_contained)
    mp.setattr(ConditionalAI, "SetContainedAI", _Old.set_contained)
    mp.setattr(PlainAI, "SetScriptModule", _Old.set_script_module)
    mp.setattr(PreprocessingAI, "SetPreprocessingMethod", _Old.set_pre)


# ── The differential harness ──────────────────────────────────────────────────

class _Ctx:
    """A dump's labels (the retired ai_row_dump's, C runtime phase 2 Task
    17): AI nodes `n<k>` by GetID offset, conditions `c<k>` by GetObjID
    offset, ships by name, anything else by type; child-list versions by
    first-seen order."""

    def __init__(self, base_ai, base_obj):
        self.base_ai, self.base_obj, self.versions = base_ai, base_obj, {}

    def label(self, o):
        if o is None:
            return None
        if isinstance(o, ai.ArtificialIntelligence):
            return "n%d" % (o.GetID() - self.base_ai)
        if isinstance(o, ai.TGCondition):
            return "c%d" % (o.GetObjID() - self.base_obj)
        if isinstance(o, ShipClass):
            return "ship:%s" % o.GetName()
        return "<%s>" % type(o).__name__

    def value(self, v, depth=0):
        if v is None or isinstance(v, (bool, str)):
            return v
        if isinstance(v, int):
            return ["int", type(v).__name__, int(v)]
        if isinstance(v, float):
            return ["f", v.hex()]
        if depth > 4:
            return "<deep>"
        if isinstance(v, (list, tuple)):
            return [type(v).__name__] + [self.value(x, depth + 1) for x in v]
        if isinstance(v, dict):
            return ["dict"] + sorted([repr(k), self.value(x, depth + 1)]
                                     for k, x in v.items())
        return self.label(v)

    def handle(self, h):
        return h if h < 0 else self.label(_h.combat_row_object(h))


_REFS = ("ain_ship", "ain_contained", "ain_current_child")
_REF_LISTS = ("ain_ais", "ain_conditions", "ain_focused", "ain_active",
              "ain_untried")
_ADDRS = ("ain_pre_inst_addr", "ain_eval_fn_addr", "ain_memo_fn_addr",
          "ain_arity_inst_addr", "ain_script_inst_addr", "cond_inst_addr",
          "ain_memo_verdict_fn_addr")


def _dump(o, ctx):
    """An object's record (handles and addresses labelled), its members (the
    native field read) and its instance dict's keys with their types."""
    out = {"type": type(o).__name__, "label": ctx.label(o)}
    h = handle_of(o)
    row = None
    if h is not None:
        row = {}
        for k, v in sorted(_h.combat_dump(h).items()):
            if k in _REFS:
                v = ctx.handle(v)
            elif k in _REF_LISTS:
                v = [ctx.handle(x) for x in v]
            elif k in _ADDRS:
                v = "<addr>" if v else 0
            elif k in ("ain_pre_method_id", "ain_arity_method_id"):
                v = "set" if v >= 0 else v
            elif k == "ain_ais_version":
                v = "v%d" % ctx.versions.setdefault(v, len(ctx.versions))
            else:
                v = cv.canon(v)
            row[k] = v
    out["row"] = row
    out["members"] = {k: ctx.value(v) for k, v in
                      sorted(ai_fields.fields(o).items())} if h is not None \
        else None
    out["dict"] = {k: type(v).__name__ for k, v in sorted(o.__dict__.items())}
    return out


class _NoRow:
    """A member the mirror cannot name (-2)."""

    def AddHandler(self, handler):
        pass


def _run(scenario, oracle):
    """`scenario(made)` on fresh id counters, with the old bodies installed
    when `oracle`: a dump of every object it put in `made`, plus what it
    returned."""
    saved_ai = ai.ArtificialIntelligence._next_id
    saved_ctr = obj_ids.COUNTER.next
    with pytest.MonkeyPatch.context() as mp:
        if oracle:
            _install_oracle(mp)
        ai.ArtificialIntelligence._next_id = 5000
        obj_ids.COUNTER.next = 700000
        try:
            made = []
            extra = scenario(made)
            ctx = _Ctx(5000, 700000)
            out = [_dump(o, ctx) for o in made]
            out.append(ctx.value(extra) if extra is not None else None)
        finally:
            ai.ArtificialIntelligence._next_id = saved_ai
            obj_ids.COUNTER.next = saved_ctr
    return out, extra


def _same(scenario):
    """The scenario's dumps and result, old bodies against new; the new
    run's result, as returned."""
    old, _x = _run(scenario, True)
    new, extra = _run(scenario, False)
    assert new == old
    return extra


def _ship():
    ship = ShipClass()
    ship.SetName("B5")
    return ship


def _plain(name="leaf"):
    return PlainAI(None, name)


# ── one host call each ────────────────────────────────────────────────────────

class _Recorder:
    def __init__(self, real):
        self._real = real
        self.calls = []

    def __getattr__(self, name):
        attr = getattr(self._real, name)
        if not callable(attr):
            return attr

        def call(*args, **kwargs):
            self.calls.append(name)
            return attr(*args, **kwargs)
        return call


@pytest.fixture
def host_calls(monkeypatch):
    rec = _Recorder(_h)
    monkeypatch.setattr(nc, "_h", rec)
    monkeypatch.setattr(ai, "_h", rec)
    yield rec
    monkeypatch.undo()


def _probe_module(monkeypatch, cls_name="_B5Probe"):
    """AI.PlainAI.<cls_name>: a module defining that class (SetScriptModule's
    import), registered in sys.modules."""
    import AI.PlainAI  # noqa: F401  the package, as the SDK's own scripts
    mod = types.ModuleType("AI.PlainAI." + cls_name)

    class Script:
        def __init__(self, code_ai):
            self.pCodeAI = code_ai

        def GotFocus(self):
            pass
    Script.__name__ = cls_name
    setattr(mod, cls_name, Script)
    monkeypatch.setitem(sys.modules, "AI.PlainAI." + cls_name, mod)
    return cls_name


class _Bare:
    def Update(self):
        return 0


# ── the mutators equal the old bodies ─────────────────────────────────────────

def test_priority_list_add_sorts_stably_by_int_priority():
    """PriorityListAI.AddAI (was test_priority_list_add_equals_the_old_body,
    Task 17 fix round 1): the entry `(int(priority), node)` appended and the
    list sorted by priority, stably (equal priorities keep their order);
    int(True), int(3.0) and int("0") as Python's; a member the mirror
    cannot name and None kept in place; a member twice."""
    pl = ai.PriorityListAI_Create(_ship(), "pl")
    a, b, c, d = (_plain(n) for n in "abcd")
    norow = _NoRow()
    pl.AddAI(a, 2)
    pl.AddAI(b, 1)
    pl.AddAI(c, 1)                      # stable: after b
    pl.AddAI(d, True)                   # int(True) == 1
    pl.AddAI(norow, 3.0)                # a -2 member, int(3.0)
    pl.AddAI(None, "0")                 # None (-2), int("0")
    pl.AddAI(a, -1)                     # a member twice
    got = ai_fields.get(pl, "_ais")
    assert [p for p, _n in got] == [-1, 0, 1, 1, 1, 2, 3]
    want = [a, None, b, c, d, a, norow]
    assert all(x is y for (_p, x), y in zip(got, want)), got


def test_sequence_and_random_add_append_in_order():
    """SequenceAI / RandomAI AddAI (was test_sequence_and_random_add_equal_
    the_old_bodies, Task 17 fix round 1): appended in call order, a member
    the mirror cannot name, None and a repeat included; RandomAI's untried
    pool gains each member too."""
    s = ai.SequenceAI_Create(_ship(), "seq")
    r = ai.RandomAI_Create(None, "rnd")
    a, b = _plain("a"), _plain("b")
    norow = _NoRow()
    for x in (a, norow, None, b, a):
        s.AddAI(x)
    for x in (b, None, a):
        r.AddAI(x)
    got = ai_fields.get(s, "_ais")
    assert len(got) == 5
    assert all(x is y for x, y in zip(got, (a, norow, None, b, a))), got
    assert [type(x).__name__ for x in ai_fields.get(r, "_untried")] == [
        "PlainAI", "NoneType", "PlainAI"]
    assert all(x is y for x, y in zip(ai_fields.get(r, "_ais"), (b, None, a)))


def test_add_condition_watches_and_activates_late():
    """ConditionalAI.AddCondition (was test_add_condition_equals_the_old_
    body, Task 17 fix round 1): the condition appended (a -2 member kept in
    place), the node registered as its handler, and a condition added to a
    node already active in its tree activated at once; one added before
    stays inactive."""
    cnd = ai.ConditionalAI_Create(_ship(), "cnd")
    live = ai.ConditionalAI_Create(None, "live")
    c1, c2, c3 = TGCondition(), ConditionScript(), TGCondition()
    norow = _NoRow()
    cnd.AddCondition(c1)
    cnd.AddCondition(norow)             # a -2 member
    cnd.AddCondition(c2)
    ai_fields.put(live, "_is_active_in_tree", True)
    live.AddCondition(c3)               # late: activated at once
    got = ai_fields.get(cnd, "_conditions")
    assert len(got) == 3
    assert all(x is y for x, y in zip(got, (c1, norow, c2))), got
    assert ai_fields.live_handlers(c1) == [cnd]
    assert ai_fields.live_handlers(c2) == [cnd]
    assert [c3.IsActive(), c1.IsActive()] == [1, 0]


def test_an_add_keeps_the_version():
    pl = ai.PriorityListAI_Create(None, "pl")
    s = ai.SequenceAI_Create(None, "seq")
    for node in (pl, s):
        v0 = _h.combat_dump(handle_of(node))["ain_ais_version"]
        node.AddAI(_plain(), 0) if node is pl else node.AddAI(_plain())
        node.AddAI(_NoRow(), 0) if node is pl else node.AddAI(_NoRow())
        assert _h.combat_dump(handle_of(node))["ain_ais_version"] == v0


def test_set_contained_equals_the_old_body():
    def scenario(made):
        pre = ai.PreprocessingAI_Create(_ship(), "pre")
        cnd = ai.ConditionalAI_Create(None, "cnd")
        a, b = _plain("a"), _plain("b")
        made[:] = [pre, cnd, a, b]
        for node in (pre, cnd):
            node.SetContainedAI(a)
            node.SetContainedAI(None)
            node.SetContainedAI(_NoRow())
            node.SetContainedAI(b)
        return None
    _same(scenario)


def test_set_script_module_equals_the_old_body(monkeypatch):
    mod = _probe_module(monkeypatch)

    def scenario(made):
        p, q = ai.PlainAI_Create(_ship(), "p"), ai.PlainAI_Create(None, "q")
        made[:] = [p, q]
        p.SetScriptModule(mod)
        q.SetScriptModule("No_Such_B5_Script")      # the data-bag fallback
        return [type(p._script_instance).__name__,
                type(q._script_instance).__name__]
    assert _same(scenario) == ["_B5Probe", "_AIScriptInstance"]


class _Hooked:
    def GotFocus(self):
        pass

    def LostFocus(self):
        pass

    def DamageEvent(self, *a):
        pass

    def Update(self):
        return 0


class _Asks:
    def __getattr__(self, name):
        raise AttributeError(name)


class _Truthy:
    def __len__(self):
        return 0


def test_set_preprocessing_method_equals_the_old_body():
    def scenario(made):
        nodes = [ai.PreprocessingAI_Create(_ship(), "p%d" % i)
                 for i in range(6)]
        made[:] = nodes
        nodes[0].SetPreprocessingMethod("Update()")
        nodes[1].SetPreprocessingMethod(_Hooked(), "Update()")
        nodes[2].SetPreprocessingMethod(_Asks(), "Update")
        nodes[3].SetPreprocessingMethod(_Truthy(), None)
        nodes[4].SetPreprocessingMethod(None, "Update")
        nodes[5].SetPreprocessingMethod(_Hooked(), "Update")
        nodes[5].SetPreprocessingMethod("Other")      # replaced
        return [n._preprocessing_method for n in nodes]
    _same(scenario)


def test_a_method_whose_truth_raises_writes_as_the_old_body():
    class Bad:
        def __bool__(self):
            raise ZeroDivisionError("truth")

    def scenario(made):
        one = ai.PreprocessingAI_Create(None, "one")
        two = ai.PreprocessingAI_Create(None, "two")
        made[:] = [one, two]
        for call in (lambda: one.SetPreprocessingMethod(Bad()),
                     lambda: two.SetPreprocessingMethod(_Hooked(), Bad())):
            with pytest.raises(ZeroDivisionError):
                call()
        return None
    _same(scenario)


def test_a_node_declaring_both_focus_fields_equals_the_old_body():
    """The focus flags read the OTHER focus field (a mod's multiple
    inheritance): the descriptors' path."""
    class Both(PlainAI, PreprocessingAI):
        pass

    def scenario(made):
        n = Both(None, "both")
        made[:] = [n]
        n.SetPreprocessingMethod(_Hooked(), "Update")
        ai_fields.set(n, "_script_instance", _Bare())
        n.SetPreprocessingMethod(_Hooked(), "Update")
        ai_fields.set(n, "_script_instance", None)
        n.SetPreprocessingMethod(_Hooked(), "Update")
        return None
    _same(scenario)


# ── the paths handed to the descriptors ──────────────────────────────────────

def _all_mutations(made):
    _mutate(_all_nodes(made))


def _all_nodes(made):
    ship = _ship()
    pl = ai.PriorityListAI_Create(ship, "pl")
    s = ai.SequenceAI_Create(None, "seq")
    r = ai.RandomAI_Create(None, "rnd")
    pre = ai.PreprocessingAI_Create(None, "pre")
    cnd = ai.ConditionalAI_Create(None, "cnd")
    p = ai.PlainAI_Create(None, "p")
    a = _plain("a")
    c = TGCondition()
    made[:] = [pl, s, r, pre, cnd, p, a, c]
    return made + [_NoRow(), _NoRow(), _Hooked()]


def _mutate(objs):
    pl, s, r, pre, cnd, p, a, c, x, y, hooked = objs
    pl.AddAI(a, 2)
    pl.AddAI(x, 1)
    s.AddAI(a)
    s.AddAI(None)
    r.AddAI(a)
    pre.SetContainedAI(a)
    cnd.SetContainedAI(y)
    cnd.AddCondition(c)
    pre.SetPreprocessingMethod(hooked, "Update")


def test_a_priority_too_large_for_the_row_is_refused_as_before():
    """AddAI's `int(priority)` then the record's int64: a priority past it
    is refused (TypeError, "cannot hold"), a non-number raises int()'s own
    error, nothing written (C runtime phase 2 Task 17: the old bodies'
    answers, from the C method)."""
    pl = ai.PriorityListAI_Create(None, "pl")
    pl.AddAI(_plain(), 1)
    with pytest.raises(TypeError, match="cannot hold"):
        pl.AddAI(_plain(), 1 << 70)
    with pytest.raises(ValueError):
        pl.AddAI(_plain(), "x")
    # B5 review T2: `int(None)`'s TypeError, as the old body's.
    with pytest.raises(TypeError, match="NoneType"):
        pl.AddAI(_plain(), None)
    assert len(pl.GetAIs()) == 1


# ── the BuilderAI activation ─────────────────────────────────────────────────

def test_the_walk_runs_the_builder_body_directly():
    mod = _module(BuilderCreate1=lambda ship: _plain("built"))
    b = ai.BuilderAI_Create(ShipClass(), "R", mod)
    b.AddAIBlock("A", "BuilderCreate1")
    ai_driver.tick_ai(b, 0.01)
    assert ai_fields.attr(b, "_activated") and ai_fields.attr(b, "_contained_ai").GetName() == "built"


def _module(**funcs):
    name = "_b5_builder_%d" % next(_counter)
    mod = types.ModuleType(name)
    for k, v in funcs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return name


_counter = itertools.count()


def _builder_case(blocks, deps=(), objs=(), funcs=None, module=None,
                  mutate=None):
    """A builder scenario: the (failed, error, status, contained label,
    the builder log) the activation leaves. One module name per case, so
    both runs' messages name the same module."""
    fixed = "_b5_builder_%d" % next(_counter)

    def scenario(made, activate):
        log = []
        made_funcs = {}
        for fname, spec in (funcs or {}).items():
            def fn(ship, *args, _spec=spec, _name=fname, **kwargs):
                log.append((_name, type(ship).__name__,
                            [getattr(a, "GetName", lambda: a)() for a in args],
                            sorted(kwargs.items())))
                if callable(_spec):
                    return _spec(ship, *args, **kwargs)
                if _spec == "none":
                    return None
                return PlainAI(ship, _name)
            made_funcs[fname] = fn
        if module is None:
            mod = types.ModuleType(fixed)
            for k, v in made_funcs.items():
                setattr(mod, k, v)
            sys.modules[fixed] = mod
        name = module if module is not None else fixed
        b = BuilderAI(_ship(), "R", name)
        for k, v in blocks:
            b.AddAIBlock(k, v)
        for c, p in deps:
            b.AddDependency(c, p)
        for blk, attr, value in objs:
            b.AddDependencyObject(blk, attr, value)
        if mutate is not None:
            mutate(b)
        made[:] = [b]
        activate(b)
        contained = ai_fields.attr(b, "_contained_ai")
        return [ai_fields.attr(b, "_activated"), ai_fields.attr(b, "_activation_failed"), b._activation_error,
                ai_fields.attr(b, "_status"), None if contained is None
                else contained.GetName(), log]
    return scenario


def _same_builder(scenario):
    old, _x = _run(lambda made: scenario(made, _Old.activate_builder), False)
    new, extra = _run(
        lambda made: scenario(made, _h.aitree_activate_builder), False)
    assert new == old
    return extra


_DIAMOND = dict(
    blocks=[("D", "BuilderCreate4"), ("B", "BuilderCreate2"),
            ("C", "BuilderCreate3"), ("A", "BuilderCreate1")],
    deps=[("B", "A"), ("C", "A"), ("D", "B"), ("D", "C")],
    objs=[("A", "sTarget", "player"), ("D", "fRange", 2.5)],
    funcs={"BuilderCreate1": "ai", "BuilderCreate2": "ai",
           "BuilderCreate3": "ai", "BuilderCreate4": "ai"})


@pytest.mark.parametrize("case", [
    "diamond", "cycle", "missing", "none_root", "none_middle", "empty",
    "falsy_last", "unknown_dep", "duplicate_dep", "unpack_short",
    "unpack_long", "unpack_int", "unhashable_attr", "func_not_str",
    "raises", "not_a_package", "kwargs_not_str"])
def test_the_activation_equals_the_old_body(case):
    k = dict(_DIAMOND)
    if case == "cycle":
        k["deps"] = [("A", "D")] + k["deps"]
    elif case == "missing":
        k["funcs"] = {"BuilderCreate1": "ai"}
    elif case == "none_root":
        k["funcs"] = dict(k["funcs"], BuilderCreate4="none")
    elif case == "none_middle":
        k["funcs"] = dict(k["funcs"], BuilderCreate2="none")
    elif case == "empty":
        k = dict(blocks=[], funcs={})
    elif case == "falsy_last":
        k = dict(blocks=[("", "BuilderCreate1")],
                 funcs={"BuilderCreate1": "ai"})
    elif case == "unknown_dep":
        k["deps"] = k["deps"] + [("D", "Z")]
    elif case == "duplicate_dep":
        k["deps"] = k["deps"] + [("D", "B")]
    elif case == "unpack_short":
        k["mutate"] = lambda b: b._dependencies.append(("A",))
    elif case == "unpack_long":
        k["mutate"] = lambda b: b._dep_objects.append(("A", "x", 1, 2))
    elif case == "unpack_int":
        k["mutate"] = lambda b: b._dependencies.append(7)
    elif case == "unhashable_attr":
        k["objs"] = [("A", ["x"], 1)]
    elif case == "func_not_str":
        k["blocks"] = [("A", 17)]
        k["deps"], k["objs"] = [], []
    elif case == "raises":
        def boom(ship, *a, **kw):
            raise KeyError("boom")
        k["funcs"] = dict(k["funcs"], BuilderCreate3=boom)
    elif case == "not_a_package":
        k["module"] = "_b5_not_a_pkg.sub"
        sys.modules.setdefault("_b5_not_a_pkg", types.ModuleType(
            "_b5_not_a_pkg"))
    elif case == "kwargs_not_str":
        k["objs"] = [("A", 3, 1)]
    _same_builder(_builder_case(**k))


def test_the_diamond_builds_in_kahn_order_with_its_arguments():
    out = _same_builder(_builder_case(**_DIAMOND))
    assert out[0] is True and out[1] is False and out[4] == "BuilderCreate4"
    assert out[5] == [
        ("BuilderCreate1", "ShipClass", [], [("sTarget", "player")]),
        ("BuilderCreate2", "ShipClass", ["BuilderCreate1"], []),
        ("BuilderCreate3", "ShipClass", ["BuilderCreate1"], []),
        ("BuilderCreate4", "ShipClass", ["BuilderCreate2", "BuilderCreate3"],
         [("fRange", 2.5)])]


def test_the_error_messages_are_the_old_ones():
    cyc = _builder_case(**dict(_DIAMOND, deps=[("A", "D")] + _DIAMOND["deps"]))
    out = _same_builder(cyc)
    assert out[2] == ("RuntimeError",
                      "cyclic dependency in BuilderAI: ['D', 'B', 'C', 'A']")
    falsy = _builder_case(blocks=[("", "BuilderCreate1")],
                          funcs={"BuilderCreate1": "ai"})
    assert _same_builder(falsy)[2] == (
        "RuntimeError", "BuilderAI root block '' returned None")


def test_each_builder_is_looked_up_at_its_call(monkeypatch):
    """The vector recorder wraps BuilderCreateN in the module: a builder
    replaced by an earlier block's call is the one called."""
    called = []

    def first(ship):
        sys.modules[name].BuilderCreate2 = lambda s, a: (
            called.append("replacement") or PlainAI(s, "R2"))
        return PlainAI(ship, "R1")

    name = _module(BuilderCreate1=first,
                   BuilderCreate2=lambda s, a: called.append("original"))
    b = BuilderAI(_ship(), "R", name)
    b.AddAIBlock("A", "BuilderCreate1")
    b.AddAIBlock("B", "BuilderCreate2")
    b.AddDependency("B", "A")
    _h.aitree_activate_builder(b)
    assert called == ["replacement"] and ai_fields.attr(b, "_contained_ai").GetName() == "R2"


def test_a_dotted_module_not_imported_is_imported_by_name(monkeypatch):
    seen = []
    real = builtins.__import__

    def spy(name, *a, **k):
        seen.append((name, a, k))
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", spy)
    for activate in (_Old.activate_builder, _h.aitree_activate_builder):
        sys.modules.pop("_b5_not_a_pkg.sub", None)
        sys.modules.setdefault("_b5_not_a_pkg",
                               types.ModuleType("_b5_not_a_pkg"))
        b = BuilderAI(None, "R", "_b5_not_a_pkg.sub")
        b.AddAIBlock("A", "BuilderCreate1")
        del seen[:]
        activate(b)
        assert [s for s in seen if s[0].startswith("_b5")] == [
            ("_b5_not_a_pkg.sub", (), {})]
        assert b._activation_error[0] == "ModuleNotFoundError"


@pytest.mark.parametrize("case", ["ok", "cycle", "unpack_int"])
def test_import_sys_is_the_first_statement(case, monkeypatch):
    """B5 review L1: the old body's `import sys` ran first, outside its
    `try:`, so a patched ``__import__`` sees ``'sys'`` before any other
    import, on every path, the ones failing before the module lookup
    included."""
    seen = []
    real = builtins.__import__

    def spy(name, *a, **k):
        seen.append(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", spy)
    k = dict(_DIAMOND)
    if case == "cycle":
        k["deps"] = [("A", "D")] + k["deps"]
    elif case == "unpack_int":
        k["mutate"] = lambda b: b._dependencies.append(7)
    logs = []
    for activate in (_Old.activate_builder, _h.aitree_activate_builder):
        during = []

        def traced(b, _activate=activate, _during=during):
            del seen[:]
            try:
                _activate(b)
            finally:
                _during[:] = seen
        out = _builder_case(**k)([], traced)
        # The body's own imports (the builders' constructions import too).
        logs.append(([s for s in during if s == "sys" or s.startswith("_b5")],
                     during[:1], out[1]))
    assert logs[0] == logs[1]
    assert logs[0][1] == ["sys"] and logs[0][0].count("sys") == 1, logs


def test_an_error_importing_sys_propagates_and_sets_nothing(monkeypatch):
    """B5 review L1: `import sys` is outside the old body's `try:`, so its
    Exception is raised, not captured into `_activation_error`."""
    real = builtins.__import__

    def refuse(name, *a, **k):
        if name == "sys":
            raise ImportError("no sys")
        return real(name, *a, **k)
    for activate in (_Old.activate_builder, _h.aitree_activate_builder):
        b = BuilderAI(_ship(), "R", _module(
            BuilderCreate1=lambda s: PlainAI(s, "x")))
        b.AddAIBlock("A", "BuilderCreate1")
        with monkeypatch.context() as mp:
            mp.setattr(builtins, "__import__", refuse)
            with pytest.raises(ImportError, match="no sys"):
                activate(b)
        assert ai_fields.attr(b, "_activated") is False and ai_fields.attr(b, "_activation_failed") is False
        assert b._activation_error is None and ai_fields.attr(b, "_status") != US_DONE


def test_note_growth_is_called_by_name_once_on_success(monkeypatch):
    log = []
    monkeypatch.setattr(gc_freeze, "note_growth", lambda: log.append("grow"))
    ok = _module(BuilderCreate1=lambda s: PlainAI(s, "x"))
    b = BuilderAI(_ship(), "R", ok)
    b.AddAIBlock("A", "BuilderCreate1")
    _h.aitree_activate_builder(b)
    assert log == ["grow"]
    bad = BuilderAI(_ship(), "R", _module())
    bad.AddAIBlock("A", "BuilderCreate1")
    _h.aitree_activate_builder(bad)
    assert log == ["grow"] and ai_fields.attr(bad, "_activation_failed")


def test_note_growth_is_reached_through_sys_modules(monkeypatch):
    """Hygiene Task 5 slice 5J (T5-34): `gc_freeze.note_growth()` is a named
    callout through callout.h, so the module sys.modules holds at the call
    is the one found (a module replaced there), not a global of
    ai_driver's. The C path runs once with the real module first, so a
    module held from that call would be the real one (hygiene Task 5 slice
    5T)."""
    real = []
    monkeypatch.setattr(gc_freeze, "note_growth", lambda: real.append("grow"))
    first = BuilderAI(_ship(), "R", _module(BuilderCreate1=lambda s: PlainAI(s, "x")))
    first.AddAIBlock("A", "BuilderCreate1")
    _h.aitree_activate_builder(first)
    assert real == ["grow"]
    log = []
    fake = types.ModuleType("engine.core.gc_freeze")
    fake.note_growth = lambda: log.append("grow")
    monkeypatch.setitem(sys.modules, "engine.core.gc_freeze", fake)
    b = BuilderAI(_ship(), "R", _module(BuilderCreate1=lambda s: PlainAI(s, "x")))
    b.AddAIBlock("A", "BuilderCreate1")
    _h.aitree_activate_builder(b)
    assert log == ["grow"] and real == ["grow"]
    assert ai_fields.attr(b, "_activation_failed") is False


def test_the_captures_us_done_is_read_once(monkeypatch):
    """Hygiene Task 5 slice 5J (T5-34): the capture's US_DONE is ai_driver's
    (the same value source), read once and held, no longer looked up per
    capture. Nothing rebinds ai_driver.US_DONE after its import (the 5J
    census), so a rebinding here is the only way to see the hold."""
    assert _failed_status() == US_DONE
    monkeypatch.setattr(ai_driver, "US_DONE", US_DONE + 40)
    assert _failed_status() == US_DONE


def test_an_install_drops_the_held_us_done():
    """The held US_DONE belongs to the globals installed: a new install's
    first capture reads its own."""
    try:
        _h.aitree_builder_install(dict(vars(ai_driver), US_DONE=US_DONE + 40))
        assert _failed_status() == US_DONE + 40
    finally:
        _h.aitree_builder_install(vars(ai_driver))
    assert _failed_status() == US_DONE


def _failed_status():
    """A failed activation's `_status` (the capture's write)."""
    bad = BuilderAI(_ship(), "R", _module())
    bad.AddAIBlock("A", "BuilderCreate1")
    _h.aitree_activate_builder(bad)
    assert ai_fields.attr(bad, "_activation_failed") is True
    return ai_fields.attr(bad, "_status")


def test_a_raising_note_growth_is_captured(monkeypatch):
    def boom():
        raise OSError("grow")

    for activate in (_Old.activate_builder, _h.aitree_activate_builder):
        monkeypatch.setattr(gc_freeze, "note_growth", boom)
        b = BuilderAI(_ship(), "R", _module(
            BuilderCreate1=lambda s: PlainAI(s, "x")))
        b.AddAIBlock("A", "BuilderCreate1")
        activate(b)
        assert ai_fields.attr(b, "_activated") is True and ai_fields.attr(b, "_activation_failed") is True
        assert b._activation_error == ("OSError", "grow")
        assert ai_fields.attr(b, "_status") == US_DONE


def test_a_base_exception_propagates_and_sets_nothing():
    class Stop(BaseException):
        pass

    def stop(ship):
        raise Stop("out")

    for activate in (_Old.activate_builder, _h.aitree_activate_builder):
        b = BuilderAI(_ship(), "R", _module(BuilderCreate1=stop))
        b.AddAIBlock("A", "BuilderCreate1")
        with pytest.raises(Stop):
            activate(b)
        assert ai_fields.attr(b, "_activated") is False and ai_fields.attr(b, "_activation_failed") is False
        assert b._activation_error is None


def test_the_capture_runs_as_an_except_block():
    """`str(e)` raising inside the capture: the new error's context is the
    captured one, and sys.exc_info() inside it is the captured error."""
    seen = []

    class Odd(Exception):
        def __str__(self):
            seen.append(type(sys.exc_info()[1]).__name__)
            raise LookupError("str")

    def odd(ship):
        raise Odd()

    results = []
    for activate in (_Old.activate_builder, _h.aitree_activate_builder):
        b = BuilderAI(_ship(), "R", _module(BuilderCreate1=odd))
        b.AddAIBlock("A", "BuilderCreate1")
        with pytest.raises(LookupError) as info:
            activate(b)
        results.append((type(info.value.__context__).__name__,
                        ai_fields.attr(b, "_activation_failed"), b._activation_error))
        assert sys.exc_info() == (None, None, None)
    assert results[0] == results[1] == ("Odd", True, None)
    assert seen == ["Odd", "Odd"]


def test_the_root_writes_are_native(host_calls):
    mod = _module(BuilderCreate1=lambda s: PlainAI(s, "x"))
    b = BuilderAI(_ship(), "R", mod)
    b.AddAIBlock("A", "BuilderCreate1")
    PlainAI(None, "warm")               # its type's row plan, made once
    host_calls.calls.clear()
    _h.aitree_activate_builder(b)
    # The block's PlainAI construction is its C __init__ (C runtime phase 2
    # Task 17: no host call by name), and the root's `_contained_ai` and
    # `_activated` writes make none.
    assert host_calls.calls == []
    assert ai_fields.attr(b, "_activated") is True and ai_fields.attr(b, "_contained_ai").GetName() == "x"


def test_the_activation_off_the_main_thread_is_refused(monkeypatch):
    """Off the main thread the root writes are refused
    (RuntimeError, nothing written: AB-2; C runtime phase 2 Task 17 -- the
    descriptors used to queue them)."""
    built = PlainAI(None, "x")          # a construction off main raises
    mod = _module(BuilderCreate1=lambda s: built)
    b = BuilderAI(_ship(), "R", mod)
    b.AddAIBlock("A", "BuilderCreate1")
    with pytest.MonkeyPatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError, match="main thread"):
            _h.aitree_activate_builder(b)
    assert ai_fields.get(b, "_activated") is False
    assert ai_fields.get(b, "_contained_ai") is None


