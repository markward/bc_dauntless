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
* ``ai_driver._activate_builder`` forwards to ``aitree_activate_builder``,
  which the walk runs directly (a patch of the name is not seen), and
  which does what the old body did: the Kahn order, the module lookup, the
  builder looked up per block at call time, the SDK call
  ``fn(ship, *dep_args, **kwargs)``, the error capture (messages included),
  ``gc_freeze.note_growth()`` by name, a BaseException propagating.
"""
from tests.helpers import obj_ids  # noqa: E402
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import builtins
import itertools
import re
import sys
import threading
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
from engine.core import ids
from tests.helpers import ai_row_dump as rd

US_DONE = ai_driver.US_DONE


# ── The ORACLE: the old Python bodies, frozen at b5a32ad60 ──────────────────

class _Old:
    @staticmethod
    def pl_add(self, ai_, priority=0):
        entries = list(self._ais)
        entries.append((int(priority), ai_))
        entries.sort(key=lambda pair: pair[0])
        type(self)._ais.edit(self, entries)

    @staticmethod
    def seq_add(self, ai_):
        type(self)._ais.edit(self, tuple(self._ais) + (ai_,))

    @staticmethod
    def rnd_add(self, ai_):
        type(self)._ais.edit(self, tuple(self._ais) + (ai_,))
        self._untried.append(ai_)

    @staticmethod
    def set_contained(self, ai_):
        self._contained_ai = ai_

    @staticmethod
    def add_condition(self, cond):
        self._conditions = tuple(self._conditions) + (cond,)
        cond.AddHandler(self)
        register = getattr(cond, "RegisterExternalFunctions", None)
        if callable(register):
            register(self)
        if self._is_active_in_tree:
            cond.SetActive()

    @staticmethod
    def set_script_module(self, module_name):
        self._script_module = module_name
        try:
            mod = __import__("AI.PlainAI." + module_name, None, None,
                             [module_name])
            cls = getattr(mod, module_name, None)
            if cls is not None:
                self._script_instance = cls(self)
                return
        except (ImportError, AttributeError):
            pass
        self._script_instance = ai._AIScriptInstance(self)

    @staticmethod
    def set_pre(self, *args):
        def _normalize_method_name(name):
            if isinstance(name, str) and name.endswith("()"):
                return name[:-2]
            return name

        if len(args) == 1:
            self._preprocessing_method = _normalize_method_name(args[0])
            self._preprocessing_instance = ai._AIScriptInstance(self)
        elif len(args) >= 2:
            from engine.appc.ai_optimized import optimized_version_of
            instance = optimized_version_of(args[0])
            self._preprocessing_instance = instance
            self._preprocessing_method = _normalize_method_name(args[1])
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
                results[name] = fn(ai_._ship, *dep_args, **kwargs)
            last = sorted_names[-1] if sorted_names else None
            last_result = results.get(last) if last else None
            if last_result is None:
                raise RuntimeError(
                    f"BuilderAI root block {last!r} returned None")
            ai_._contained_ai = last_result
            ai_._activated = True
            ai_driver.gc_freeze.note_growth()
        except Exception as e:
            ai_._activation_failed = True
            ai_._activation_error = (type(e).__name__, str(e))
            ai_._status = US_DONE


def _install_oracle(mp):
    mp.setattr(PriorityListAI, "AddAI", _Old.pl_add)
    mp.setattr(SequenceAI, "AddAI", _Old.seq_add)
    mp.setattr(RandomAI, "AddAI", _Old.rnd_add)
    mp.setattr(PreprocessingAI, "SetContainedAI", _Old.set_contained)
    mp.setattr(ConditionalAI, "SetContainedAI", _Old.set_contained)
    mp.setattr(ConditionalAI, "AddCondition", _Old.add_condition)
    mp.setattr(PlainAI, "SetScriptModule", _Old.set_script_module)
    mp.setattr(PreprocessingAI, "SetPreprocessingMethod", _Old.set_pre)


# ── The differential harness ──────────────────────────────────────────────────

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
            ctx = rd.Ctx(5000, 700000)
            out = [rd.dump(o, ctx) for o in made]
            out += [_a2_row(o) for o in made]
            out.append(ctx.value(extra) if extra is not None else None)
        finally:
            ai.ArtificialIntelligence._next_id = saved_ai
            obj_ids.COUNTER.next = saved_ctr
    return out, extra


#: The row keys ai_row_dump's projection drops (its R3 shape is pre-A2):
#: compared here too, an address as whether it is its attribute's id().
_A2_ADDR = {"ain_script_inst_addr": "_script_instance",
            "cond_inst_addr": "_instance"}


def _a2_row(obj):
    h = handle_of(obj)
    if h is None:
        return None
    try:
        raw = _h.combat_dump(h)
    except ValueError:
        return "<stale>"
    out = {}
    for k in sorted(rd._A2_ROW_KEYS & set(raw)):
        v = raw[k]
        if k in _A2_ADDR and v:
            v = "=" if v == id(getattr(obj, _A2_ADDR[k], None)) else "<other>"
        elif k == "ain_memo_verdict_fn_addr" and v:
            v = "<addr>"
        out[k] = v
    return out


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
    nc._forget_available()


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


@pytest.mark.parametrize("case", [
    "pl_add", "seq_add", "rnd_add", "pre_contained", "cnd_contained",
    "add_condition", "script_module", "pre_one", "pre_two"])
def test_each_mutator_is_one_host_call(case, host_calls, monkeypatch):
    a, b = _plain("a"), _plain("b")
    cond = TGCondition()
    if case == "script_module":
        mod = _probe_module(monkeypatch)
    nodes = {
        "pl_add": lambda: ai.PriorityListAI_Create(None, "pl"),
        "seq_add": lambda: ai.SequenceAI_Create(None, "seq"),
        "rnd_add": lambda: ai.RandomAI_Create(None, "rnd"),
        "pre_contained": lambda: ai.PreprocessingAI_Create(None, "pre"),
        "cnd_contained": lambda: ai.ConditionalAI_Create(None, "cnd"),
        "add_condition": lambda: ai.ConditionalAI_Create(None, "cnd"),
        "script_module": lambda: ai.PlainAI_Create(None, "plain"),
        "pre_one": lambda: ai.PreprocessingAI_Create(None, "pre"),
        "pre_two": lambda: ai.PreprocessingAI_Create(None, "pre"),
    }
    node = nodes[case]()
    host_calls.calls.clear()
    want = {
        "pl_add": lambda: node.AddAI(b, 3),
        "seq_add": lambda: node.AddAI(b),
        "rnd_add": lambda: node.AddAI(b),
        "pre_contained": lambda: node.SetContainedAI(b),
        "cnd_contained": lambda: node.SetContainedAI(b),
        "add_condition": lambda: node.AddCondition(cond),
        "script_module": lambda: node.SetScriptModule(mod),
        "pre_one": lambda: node.SetPreprocessingMethod("Update()"),
        "pre_two": lambda: node.SetPreprocessingMethod(_Bare(), "Update"),
    }
    names = {
        "pl_add": "ai_add_child", "seq_add": "ai_add_child",
        "rnd_add": "ai_add_child", "pre_contained": "ai_set_contained",
        "cnd_contained": "ai_set_contained",
        "add_condition": "ai_add_condition",
        "script_module": "ai_set_script_instance",
        "pre_one": "ai_set_preprocessing", "pre_two": "ai_set_preprocessing",
    }
    if case in ("pl_add", "seq_add", "rnd_add"):
        # A second add: the existing members are read from the row in C.
        (node.AddAI(a, 1) if case == "pl_add" else node.AddAI(a))
        host_calls.calls.clear()
    want[case]()
    assert host_calls.calls == [names[case]]


class _Bare:
    def Update(self):
        return 0


# ── the mutators equal the old bodies ─────────────────────────────────────────

def test_priority_list_add_equals_the_old_body():
    def scenario(made):
        pl = ai.PriorityListAI_Create(_ship(), "pl")
        a, b, c, d = (_plain(n) for n in "abcd")
        made[:] = [pl, a, b, c, d]
        pl.AddAI(a, 2)
        pl.AddAI(b, 1)
        pl.AddAI(c, 1)                      # stable: after b
        pl.AddAI(d, True)                   # int(True) == 1
        pl.AddAI(_NoRow(), 3.0)             # a -2 member, int(3.0)
        pl.AddAI(None, "0")                 # None (-2), int("0")
        pl.AddAI(a, -1)                     # a member twice
        return [p for p, _n in pl._ais]
    assert _same(scenario) == [-1, 0, 1, 1, 1, 2, 3]


def test_sequence_and_random_add_equal_the_old_bodies():
    def scenario(made):
        s = ai.SequenceAI_Create(_ship(), "seq")
        r = ai.RandomAI_Create(None, "rnd")
        a, b = _plain("a"), _plain("b")
        made[:] = [s, r, a, b]
        for x in (a, _NoRow(), None, b, a):
            s.AddAI(x)
        for x in (b, None, a):
            r.AddAI(x)
        return [type(x).__name__ for x in r._untried]
    _same(scenario)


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


def test_add_condition_equals_the_old_body():
    def scenario(made):
        cnd = ai.ConditionalAI_Create(_ship(), "cnd")
        live = ai.ConditionalAI_Create(None, "live")
        c1, c2, c3 = TGCondition(), ConditionScript(), TGCondition()
        made[:] = [cnd, live, c1, c2, c3]
        cnd.AddCondition(c1)
        cnd.AddCondition(_NoRow())          # a -2 member
        cnd.AddCondition(c2)
        live._is_active_in_tree = True
        live.AddCondition(c3)               # late: activated at once
        return [c3.IsActive(), c1.IsActive()]
    assert _same(scenario) == [1, 0]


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
        n._script_instance = _Bare()
        n.SetPreprocessingMethod(_Hooked(), "Update")
        n._script_instance = None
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


def test_off_the_main_thread_the_writes_queue_as_the_old_bodies(monkeypatch):
    def scenario(made):
        objs = _all_nodes(made)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(nc, "_MAIN_IDENT", threading.get_ident() + 1)
            _mutate(objs)
        nc.drain()
        return None
    _same(scenario)


def test_row_less_nodes_equal_the_old_bodies():
    def dicts(oracle):
        with pytest.MonkeyPatch.context() as mp:
            if oracle:
                _install_oracle(mp)
            nc._unconfigure()
            try:
                made = []
                _all_mutations(made)
                assert all(handle_of(o) is None for o in made)
                return [sorted((k, type(v).__name__)
                               for k, v in o.__dict__.items()) for o in made]
            finally:
                nc.configure({})
    assert dicts(False) == dicts(True)


def test_a_class_with_its_own_setattr_sees_every_assignment():
    log = []

    class Watched(ConditionalAI):
        def __setattr__(self, name, value):
            log.append(name)
            super().__setattr__(name, value)

    def scenario(made):
        del log[:]
        n = Watched(None, "w")
        made[:] = [n]
        del log[:]
        n.SetContainedAI(_plain())
        n.AddCondition(TGCondition())
        return list(log)
    assert _same(scenario) == ["_contained_ai", "_conditions"]


def test_a_class_with_its_own_child_descriptor_takes_it():
    """B5 review T1: the edit is handed to the class's OWN descriptor (a spy
    subclass of the stock one logs each edit), not done by the C fast path,
    and the result equals the old body's."""
    edits = []

    class Spy(nc.OwnedChildList):
        def edit(self, obj, entries):
            edits.append((obj.GetName(), len(entries)))
            return super().edit(obj, entries)

    class Mine(SequenceAI):
        _ais = Spy(init=())

    def scenario(made):
        del edits[:]
        n = Mine(None, "mine")
        made[:] = [n]
        n.AddAI(_plain())
        n.AddAI(_NoRow())
        return list(edits)
    assert _same(scenario) == [("mine", 1), ("mine", 2)]


def test_a_priority_too_large_for_the_row_is_refused_as_before():
    def scenario(made):
        pl = ai.PriorityListAI_Create(None, "pl")
        made[:] = [pl]
        pl.AddAI(_plain(), 1)
        before = nc.setter_refusals().get("ain_ais", 0) if hasattr(
            nc, "setter_refusals") else 0
        with pytest.raises(TypeError, match="cannot hold"):
            pl.AddAI(_plain(), 1 << 70)
        with pytest.raises(ValueError):
            pl.AddAI(_plain(), "x")
        # B5 review T2: `int(None)`'s TypeError, as the old body's.
        with pytest.raises(TypeError, match="NoneType"):
            pl.AddAI(_plain(), None)
        after = nc.setter_refusals().get("ain_ais", 0) if hasattr(
            nc, "setter_refusals") else 0
        return after - before
    _same(scenario)


def test_a_stale_node_raises_as_before():
    """A node whose row is gone (`combat_unregister`: a test bug, on
    purpose): the old bodies' read fell back to the dict and their writes
    raised the binding's error; the native mutators hand such a node to the
    descriptors."""
    def scenario(made):
        nodes = [ai.PriorityListAI_Create(None, "pl"),
                 ai.SequenceAI_Create(None, "seq"),
                 ai.PreprocessingAI_Create(None, "pre"),
                 ai.ConditionalAI_Create(None, "cnd"),
                 ai.PlainAI_Create(None, "p")]
        made[:] = []
        errors = []
        calls = [lambda n: n.AddAI(_plain(), 1), lambda n: n.AddAI(_plain()),
                 lambda n: n.SetContainedAI(_plain()),
                 lambda n: n.AddCondition(TGCondition()),
                 lambda n: n.SetScriptModule("No_Such_B5_Script")]
        for node, call in zip(nodes, calls):
            _h.combat_unregister(handle_of(node))
            try:
                call(node)
                errors.append(None)
            except Exception as e:             # noqa: BLE001
                errors.append((type(e).__name__,
                               re.sub(r"\d{6,}", "<h>", str(e))))
        return errors
    _same(scenario)


def test_a_stale_node_tests_the_methods_truth_once():
    """B5 review L2: SetPreprocessingMethod on a node whose handle names
    no row runs the method's truth test ONCE (OwnedKeptMethod.__set__ hands
    its truth to `_row_write`), then raises the binding's error, as the old
    body did. (The two-argument form writes the instance first, which
    raises before the method is reached, in both bodies.)"""
    class Method(str):
        def __bool__(self):
            truths.append(1)
            return True

    def scenario(made):
        node = ai.PreprocessingAI_Create(None, "pre")
        made[:] = []
        _h.combat_unregister(handle_of(node))
        try:
            node.SetPreprocessingMethod(Method("Update"))
            return None
        except Exception as e:                 # noqa: BLE001
            return (type(e).__name__, re.sub(r"\d{6,}", "<h>", str(e)))

    counts = []
    for oracle in (True, False):
        truths = []
        out, extra = _run(scenario, oracle)
        counts.append((len(truths), extra))
    assert counts[0] == counts[1]
    assert counts[0][0] == 1 and counts[0][1] is not None, counts


# ── the BuilderAI activation ─────────────────────────────────────────────────

def test_activate_builder_is_a_forwarder():
    code = ai_driver._activate_builder.__code__
    assert "_aitree_activate_builder" in code.co_names
    assert ai_driver._aitree_activate_builder is _h.aitree_activate_builder


def test_the_walk_runs_the_builder_body_directly(monkeypatch):
    calls = []
    mod = _module(BuilderCreate1=lambda ship: _plain("built"))
    monkeypatch.setattr(ai_driver, "_activate_builder",
                        lambda a: calls.append(a))
    b = ai.BuilderAI_Create(ShipClass(), "R", mod)
    b.AddAIBlock("A", "BuilderCreate1")
    ai_driver.tick_ai(b, 0.01)
    assert calls == []
    assert b._activated and b._contained_ai.GetName() == "built"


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
        contained = b._contained_ai
        return [b._activated, b._activation_failed, b._activation_error,
                b._status, None if contained is None
                else contained.GetName(), log]
    return scenario


def _same_builder(scenario):
    old, _x = _run(lambda made: scenario(made, _Old.activate_builder), False)
    new, extra = _run(
        lambda made: scenario(made, ai_driver._activate_builder), False)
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
    ai_driver._activate_builder(b)
    assert called == ["replacement"] and b._contained_ai.GetName() == "R2"


def test_a_dotted_module_not_imported_is_imported_by_name(monkeypatch):
    seen = []
    real = builtins.__import__

    def spy(name, *a, **k):
        seen.append((name, a, k))
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", spy)
    for activate in (_Old.activate_builder, ai_driver._activate_builder):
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
    for activate in (_Old.activate_builder, ai_driver._activate_builder):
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
    for activate in (_Old.activate_builder, ai_driver._activate_builder):
        b = BuilderAI(_ship(), "R", _module(
            BuilderCreate1=lambda s: PlainAI(s, "x")))
        b.AddAIBlock("A", "BuilderCreate1")
        with monkeypatch.context() as mp:
            mp.setattr(builtins, "__import__", refuse)
            with pytest.raises(ImportError, match="no sys"):
                activate(b)
        assert b._activated is False and b._activation_failed is False
        assert b._activation_error is None and b._status != US_DONE


def test_note_growth_is_called_by_name_once_on_success(monkeypatch):
    log = []
    fake = types.SimpleNamespace(note_growth=lambda: log.append("grow"))
    monkeypatch.setattr(ai_driver, "gc_freeze", fake)
    ok = _module(BuilderCreate1=lambda s: PlainAI(s, "x"))
    b = BuilderAI(_ship(), "R", ok)
    b.AddAIBlock("A", "BuilderCreate1")
    ai_driver._activate_builder(b)
    assert log == ["grow"]
    bad = BuilderAI(_ship(), "R", _module())
    bad.AddAIBlock("A", "BuilderCreate1")
    ai_driver._activate_builder(bad)
    assert log == ["grow"] and bad._activation_failed


def test_a_raising_note_growth_is_captured(monkeypatch):
    def boom():
        raise OSError("grow")

    for activate in (_Old.activate_builder, ai_driver._activate_builder):
        monkeypatch.setattr(ai_driver, "gc_freeze",
                            types.SimpleNamespace(note_growth=boom))
        b = BuilderAI(_ship(), "R", _module(
            BuilderCreate1=lambda s: PlainAI(s, "x")))
        b.AddAIBlock("A", "BuilderCreate1")
        activate(b)
        assert b._activated is True and b._activation_failed is True
        assert b._activation_error == ("OSError", "grow")
        assert b._status == US_DONE


def test_a_base_exception_propagates_and_sets_nothing():
    class Stop(BaseException):
        pass

    def stop(ship):
        raise Stop("out")

    for activate in (_Old.activate_builder, ai_driver._activate_builder):
        b = BuilderAI(_ship(), "R", _module(BuilderCreate1=stop))
        b.AddAIBlock("A", "BuilderCreate1")
        with pytest.raises(Stop):
            activate(b)
        assert b._activated is False and b._activation_failed is False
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
    for activate in (_Old.activate_builder, ai_driver._activate_builder):
        b = BuilderAI(_ship(), "R", _module(BuilderCreate1=odd))
        b.AddAIBlock("A", "BuilderCreate1")
        with pytest.raises(LookupError) as info:
            activate(b)
        results.append((type(info.value.__context__).__name__,
                        b._activation_failed, b._activation_error))
        assert sys.exc_info() == (None, None, None)
    assert results[0] == results[1] == ("Odd", True, None)
    assert seen == ["Odd", "Odd"]


def test_the_root_writes_are_native(host_calls):
    mod = _module(BuilderCreate1=lambda s: PlainAI(s, "x"))
    b = BuilderAI(_ship(), "R", mod)
    b.AddAIBlock("A", "BuilderCreate1")
    PlainAI(None, "warm")               # its type's row plan, made once
    host_calls.calls.clear()
    ai_driver._activate_builder(b)
    # The block's PlainAI construction is its own init and id calls (Stage
    # 9+10 Task B6: `ai_id_init`, the old _allocate_id at the end of the
    # constructor); the root's `_contained_ai` and `_activated` writes make
    # none.
    assert host_calls.calls == ["ai_node_init", "ai_id_init"]
    assert b._activated is True and b._contained_ai.GetName() == "x"


def test_the_activation_off_the_main_thread_queues_its_writes(monkeypatch):
    built = PlainAI(None, "x")          # a construction off main raises
    mod = _module(BuilderCreate1=lambda s: built)
    b = BuilderAI(_ship(), "R", mod)
    b.AddAIBlock("A", "BuilderCreate1")
    fid = nc._fid("ain_activated")
    code = nc._push_code("PUSH_INT")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nc, "_MAIN_IDENT", threading.get_ident() + 1)
        ai_driver._activate_builder(b)
        assert _h.combat_get_scalar(handle_of(b), fid, code) == 0   # queued
    nc.drain()
    assert _h.combat_get_scalar(handle_of(b), fid, code) == 1
    assert b._contained_ai.GetName() == "x"
