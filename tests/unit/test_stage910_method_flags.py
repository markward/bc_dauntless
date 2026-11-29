"""The method flag and the AI / Condition row fields it feeds (native App
layer Stage 9+10 Task A2; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.1, §4.2
A2, §15 items 10, 12 and 15; our design).

``_method_flag(value, name)`` (C since Task 20 slice 20-B1; the Python
reference is frozen in tests/helpers/method_flag_oracle.py) says, from
`value`'s CLASS, what ``callable(getattr(value, name, None))`` is: METHOD_NONE (0, nothing
callable), METHOD_CLASS (1, a class-level plain function or a callable that
is no descriptor) or METHOD_ASK (2, decided by Python every time: the class
answers attributes through code, the attribute is another descriptor, or
the class defines ``__bool__`` / ``__len__``, since
``ConditionScript.SetActive`` tests ``if self._instance`` by truthiness).
The corpus check holds it to the SDK's own classes: every class in
``AI/PlainAI``, ``AI/Preprocessors.py`` and ``Conditions/`` (listed through
``tools/dev_sdk.py``, imported as the game imports them).

The fields: ``PlainAI._script_instance`` and ``ConditionScript._instance``
are kept instances (the row holds presence, ``id()`` and the per-name
flags, the object sits in ``<name>_keep``); the focus flags
(``ain_focus_got`` / ``ain_focus_lost``) follow the node's focus instance
(``_script_instance`` when not None, else ``_preprocessing_instance``) on a
write of either; ``TGCondition._active`` is an owned bool. Boots nothing.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import pickle
import threading

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from tests.helpers import answer_stream as ans
from tests.helpers import method_flag_oracle as oracle
from tests.helpers.row_read import get as _get_row
from engine.appc.ai import (ConditionScript, PlainAI, PreprocessingAI,
                            TGCondition, _AIScriptInstance)
from tests.helpers import ai_fields

NONE, CLASS, ASK = oracle.METHOD_NONE, oracle.METHOD_CLASS, oracle.METHOD_ASK
FOCUS = ("GotFocus", "LostFocus")
ACTIVATION = ("Activate", "Deactivate")


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen flag rule's recorded answers, one stream per test."""
    yield from ans.stream(request, "class_fact", "method_flags")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _get(obj, key):
    return _get_row(handle_of(obj), key)


# ── the flag ──────────────────────────────────────────────────────────────
# The rule tests in this section and the SDK-corpus section below assert on
# the frozen oracle alone (tests/helpers/method_flag_oracle.py): on their own
# they say nothing about production. They reach the C flags only through the
# agreement tests further down (`_assert_twins_agree`: every stock class,
# the synthetic classes, the foreign metatypes), which run the same classes
# through `_h._test_method_flags`. Deleting an agreement case leaves a rule
# test pinning only test code.

def test_the_three_values():
    assert (NONE, CLASS, ASK) == (0, 1, 2)


class _Both:
    def GotFocus(self):
        pass

    def LostFocus(self):
        pass


class _Neither:
    GotFocus = 3            # not callable, not a descriptor


class _CallableAttr:
    class _Call:
        def __call__(self):
            pass
    GotFocus = _Call()      # callable, no __get__


class _Static:
    GotFocus = staticmethod(lambda: None)


class _Prop:
    @property
    def GotFocus(self):
        return lambda: None


class _Truthy(_Both):
    def __bool__(self):
        return False


class _Sized(_Both):
    def __len__(self):
        return 0


class _Dynamic:
    def __getattr__(self, name):
        return lambda: None


class _Intercepting:
    def __getattribute__(self, name):
        return object.__getattribute__(self, name)


class _InheritsBool(_Truthy):
    pass


@pytest.mark.parametrize("cls,expected", [
    (_Both, CLASS), (_Neither, NONE), (_CallableAttr, CLASS),
    (_Static, ASK), (_Prop, ASK), (_Truthy, ASK), (_Sized, ASK),
    (_Dynamic, ASK), (_Intercepting, ASK), (_InheritsBool, ASK),
    (object, NONE)])
def test_the_rule(cls, expected):
    assert oracle._method_flag(cls(), "GotFocus") == expected


def test_none_has_no_method():
    """None is the absent instance: NONE, whatever NoneType defines."""
    assert oracle._method_flag(None, "GotFocus") == NONE


def test_the_data_bag_asks_python():
    """`_AIScriptInstance` answers every public name through `__getattr__`."""
    bag = _AIScriptInstance(None)
    for name in FOCUS + ACTIVATION:
        assert oracle._method_flag(bag, name) == ASK


def test_an_instance_level_method_is_not_seen():
    """Accepted divergence (spec R14, as `_damage_event_flag`): the class
    decides."""
    o = _Neither()
    o.LostFocus = lambda: None
    assert oracle._method_flag(o, "LostFocus") == NONE


def test_the_damage_event_flag_keeps_its_rule():
    """`_damage_event_flag` (the SelectTarget gate) tests no truthiness: a
    `__bool__` class with a class-level DamageEvent stays CLASS."""
    class Gate:
        def DamageEvent(self, e):
            pass

        def __bool__(self):
            return False
    assert oracle._damage_event_flag(Gate()) == oracle.DAMAGE_EVENT_CLASS
    assert oracle._method_flag(Gate(), "DamageEvent") == ASK


# ── the SDK corpus ────────────────────────────────────────────────────────

def _sdk_modules():
    from tools import dev_sdk  # SDK source listed as reference data (spec 2026-11-11 decision 5)
    scripts = dev_sdk.sdk_scripts()
    names = ["AI.Preprocessors"]
    for package, folder in (("AI.PlainAI", scripts / "AI" / "PlainAI"),
                            ("Conditions", scripts / "Conditions")):
        names += ["%s.%s" % (package, p.stem)
                  for p in sorted(folder.glob("*.py"))
                  if p.stem != "__init__"]
    return names


def _bare(cls):
    """An instance of `cls` with no `__init__` run, made through a subclass
    that adds only a no-op `__del__` (the SDK's `__del__`s read attributes
    `__init__` sets): every name the flag reads resolves as on `cls`."""
    sub = type(cls.__name__, (cls,), {"__del__": lambda self: None,
                                      "__module__": cls.__module__})
    return sub.__new__(sub)


def _classes_of(module_name):
    mod = importlib.import_module(module_name)
    return [v for v in vars(mod).values()
            if isinstance(v, type) and v.__module__ == mod.__name__]


def test_the_sdk_corpus_is_found():
    names = _sdk_modules()
    assert sum(n.startswith("AI.PlainAI.") for n in names) >= 20
    assert sum(n.startswith("Conditions.") for n in names) >= 30


@pytest.mark.parametrize("module_name", _sdk_modules())
def test_every_sdk_class_flag_matches_callable_getattr(module_name):
    """The flag is CLASS exactly when `callable(getattr(cls, name, None))`
    on the class (instance-free: the instance runs no `__init__`, `_bare`),
    else NONE; no SDK class asks Python."""
    classes = _classes_of(module_name)
    for cls in classes:
        inst = _bare(cls)
        for name in FOCUS + ACTIVATION + ("Update", "Reset"):
            expected = CLASS if callable(getattr(cls, name, None)) else NONE
            assert oracle._method_flag(inst, name) == expected, (
                cls.__name__, name)


def test_the_corpus_sees_both_kinds_of_hook():
    """SDK hook census (spec §15 item 15): GotFocus / LostFocus are defined
    in AI files, Activate in 5 Conditions files (and BaseAI, so every
    PlainAI script class has one), Deactivate in none."""
    seen = {name: set() for name in FOCUS + ACTIVATION}
    for module_name in _sdk_modules():
        for cls in _classes_of(module_name):
            for name in seen:
                if oracle._method_flag(_bare(cls), name) == CLASS:
                    seen[name].add(module_name)
    assert seen["GotFocus"] and seen["LostFocus"]
    assert {"Conditions.ConditionFacingToward",
            "Conditions.ConditionInLineOfSight",
            "Conditions.ConditionIncomingTorps",
            "Conditions.ConditionInPhaserFiringArc",
            "Conditions.ConditionTimer"} <= seen["Activate"]
    assert "AI.PlainAI.BaseAI" in seen["Activate"]
    assert not seen["Deactivate"]


# ── the three copies of the rule agree (A+B review M-3) ───────────────────
# The method-presence rule has three implementations, each with its own
# tests: the frozen oracle's `_method_flag` / `_class_method_flag` (Python,
# the reference), ai_mutators.cc's `method_flag` (the B5 mutators' kept-instance
# writes) and condition_edges.cc's `instance_method_state` (the edges'
# narrow "provably nothing to call" proof before a skip). The C pair is
# read through the test-only `_h._test_method_flags(value, name)`. Agreement:
# the C flag EQUALS Python's; the edge state is Current / Override exactly
# when the narrow proof holds (no `__bool__` / `__len__` / `__getattr__`,
# object's `__getattribute__`, `name` nowhere in the MRO; Override when the
# instance itself has `name`), else Stale; and a non-Stale state implies
# Python's NONE. A NONE that is not the narrow case (a non-callable class
# attribute) is Stale: B1 review N-3's standing exception, Python asked.

_CURRENT, _STALE, _OVERRIDE = 0, 1, 2
_TWIN_NAMES = FOCUS + ACTIVATION + ("Update", "DamageEvent")


_NO_CLASS_ATTR = object()
_OBJECT_GETATTRIBUTE = object.__dict__["__getattribute__"]


def _class_attr(cls, name):
    """`name` as the first class in `cls`'s MRO defines it (no descriptor
    is invoked), or _NO_CLASS_ATTR."""
    for klass in cls.__mro__:
        d = klass.__dict__
        if name in d:
            return d[name]
    return _NO_CLASS_ATTR


def _narrow_none(value, name):
    """The edges' narrow NONE proof (condition_edges.cc
    `instance_method_state`): no `__bool__` / `__len__` / `__getattr__`,
    object's `__getattribute__`, `name` nowhere in the MRO."""
    cls = type(value)
    return (all(_class_attr(cls, d) is _NO_CLASS_ATTR
                for d in ("__bool__", "__len__", "__getattr__", name))
            and _class_attr(cls, "__getattribute__") is _OBJECT_GETATTRIBUTE)


def _flag_label(value, name):
    return "flag %s.%s %s" % (type(value).__module__,
                              type(value).__qualname__, name)


def _assert_twins_agree(value, name):
    """The C flag is the frozen rule's recorded answer; the edge state is
    the narrow proof's."""
    py = ans.want(_flag_label(value, name),
                  lambda: oracle._method_flag(value, name))
    c_flag, state = _h._test_method_flags(value, name)
    where = (type(value).__name__, name)
    assert c_flag == py, where
    if _narrow_none(value, name):
        own = name in getattr(value, "__dict__", {})
        assert state == (_OVERRIDE if own else _CURRENT), where
    else:
        assert state == _STALE, where
    if state != _STALE:
        assert py == NONE, where


def _stock_twin_cases():
    from engine.appc import ai as ai_mod
    out = [("engine.appc.ai", cls) for cls in _classes_of("engine.appc.ai")
           if cls.__module__ == ai_mod.__name__]
    for module_name in _sdk_modules():
        out += [(module_name, cls) for cls in _classes_of(module_name)]
    return out


def test_the_three_copies_agree_on_every_stock_class():
    cases = _stock_twin_cases()
    assert len(cases) > 60
    for _module, cls in cases:
        inst = _bare(cls)
        for name in _TWIN_NAMES:
            _assert_twins_agree(inst, name)


class _Absent:
    pass


class _OwnHook:
    pass


@pytest.mark.parametrize("make", [
    lambda: _Both(), lambda: _Absent(), lambda: _Dynamic(), lambda: _Truthy(),
    lambda: _Sized(), lambda: _Neither(), lambda: _Static(), lambda: _Prop(),
    lambda: _Intercepting(), lambda: _CallableAttr(), lambda: _InheritsBool(),
    lambda: object(), lambda: None, lambda: _AIScriptInstance(None)],
    ids=["defined", "absent", "getattr", "bool", "len", "non-callable",
         "staticmethod", "property", "getattribute", "callable-attr",
         "inherited-bool", "object", "None", "data-bag"])
def test_the_three_copies_agree_on_synthetic_classes(make):
    for name in _TWIN_NAMES:
        _assert_twins_agree(make(), name)


def test_an_instance_level_hook_is_override_on_the_edges_only():
    """The flags read the class (R14: NONE); the edges' proof sees the
    instance's own attribute (B1 review M-1: Override, the Python path)."""
    o = _OwnHook()
    o.GotFocus = lambda: None
    _assert_twins_agree(o, "GotFocus")
    assert _h._test_method_flags(o, "GotFocus") == (NONE, _OVERRIDE)


def test_a_non_callable_class_attribute_is_the_stale_exception():
    """B1 review N-3 (standing): NONE by the flag, but not the narrow case,
    so an edge takes the Python path every time (condition_edges.h: Stale
    sends the core there)."""
    assert _h._test_method_flags(_Neither(), "GotFocus") == (NONE, _STALE)


# ── a metatype other than `type` (Task 20 slice 20-B1) ────────────────────
# The C flags read such a class with the oracle's statements (`__mro__`,
# `__dict__`, `in`, the item read), where they used to call the Python
# rule: the copies must still agree, and a metaclass's error must still
# propagate from both.

class _OrdinaryMeta(type):
    pass


class _MetaBoth(_Both, metaclass=_OrdinaryMeta):
    pass


class _MetaAbsent(metaclass=_OrdinaryMeta):
    pass


class _MetaGate(metaclass=_OrdinaryMeta):
    def DamageEvent(self, e):
        pass


class _MetaDynamic(_Dynamic, metaclass=_OrdinaryMeta):
    pass


class _MetaTruthy(_Truthy, metaclass=_OrdinaryMeta):
    pass


class _MetaStatic(metaclass=_OrdinaryMeta):
    GotFocus = staticmethod(lambda: None)


class _MetaNeither(_Neither, metaclass=_OrdinaryMeta):
    """A non-callable class attribute: NONE from the last `callable` test."""


class _MetaIntercepting(_Intercepting, metaclass=_OrdinaryMeta):
    """Its own `__getattribute__`: ASK before `__getattr__` is read."""


class _MetaSized(_Sized, metaclass=_OrdinaryMeta):
    """`__len__` alone (no `__bool__`): ASK from the `__len__` read."""


class _ForeignCallable(metaclass=_OrdinaryMeta):
    def __call__(self):
        pass


class _ForeignAttr:
    """An ordinary class whose attribute's class has a foreign metatype."""
    GotFocus = _ForeignCallable()
    DamageEvent = _ForeignCallable()


class _RaisingMeta(type):
    def __getattribute__(cls, name):
        if name == "__mro__":
            raise LookupError("no __mro__ here")
        return super().__getattribute__(name)


class _MetaRaising(_Both, metaclass=_RaisingMeta):
    pass


_FOREIGN = [_MetaBoth, _MetaAbsent, _MetaGate, _MetaDynamic, _MetaTruthy,
            _MetaStatic, _MetaNeither, _MetaIntercepting, _MetaSized,
            _ForeignAttr]


@pytest.mark.parametrize("cls,expected", [
    (_MetaNeither, NONE), (_MetaIntercepting, ASK), (_MetaSized, ASK)],
    ids=lambda c: getattr(c, "__name__", c))
def test_a_foreign_metatype_keeps_the_rule(cls, expected):
    """Each twin of a `test_the_rule` class reaches its statement-path
    branch (the last `callable` test, an own `__getattribute__`, the
    `__len__` read) and keeps its ordinary-class answer."""
    assert oracle._method_flag(cls(), "GotFocus") == expected
    assert _h._test_method_flags(cls(), "GotFocus")[0] == expected


@pytest.mark.parametrize("cls", _FOREIGN, ids=lambda c: c.__name__)
def test_the_three_copies_agree_on_a_foreign_metatype(cls):
    for name in _TWIN_NAMES:
        _assert_twins_agree(cls(), name)


def test_a_foreign_metatype_reaches_every_flag_value():
    """The foreign cases are not all one answer (each value is reached)."""
    got = {oracle._method_flag(cls(), "GotFocus") for cls in _FOREIGN}
    assert got == {NONE, CLASS, ASK}


@pytest.mark.parametrize("cls", _FOREIGN, ids=lambda c: c.__name__)
def test_the_damage_event_flag_on_a_foreign_metatype(cls):
    """The SelectTarget gate's flag (a preprocessing instance's write) is
    the oracle's `_damage_event_flag`, and the focus flags its
    `_method_flag`, for a class the C fast path cannot read."""
    n = PreprocessingAI()
    inst = cls()
    ai_fields.set(n, "_preprocessing_instance", inst)
    assert _get(n, "ain_pre_inst_damage_event") == ans.want(
        "damage event " + cls.__name__,
        lambda: oracle._damage_event_flag(inst))
    assert _focus(n) == (
        ans.want(_flag_label(inst, "GotFocus"),
                 lambda: oracle._method_flag(inst, "GotFocus")),
        ans.want(_flag_label(inst, "LostFocus"),
                 lambda: oracle._method_flag(inst, "LostFocus")))


def test_the_foreign_damage_event_cases_reach_every_value():
    got = {oracle._damage_event_flag(cls()) for cls in _FOREIGN}
    assert got == {NONE, CLASS, ASK}


def test_a_metaclass_error_propagates_from_both_flag_copies():
    v = _MetaRaising()
    for name in _TWIN_NAMES:
        with pytest.raises(LookupError, match="no __mro__ here"):
            oracle._method_flag(v, name)
        with pytest.raises(LookupError, match="no __mro__ here"):
            _h._test_method_flags(v, name)
    with pytest.raises(LookupError, match="no __mro__ here"):
        oracle._damage_event_flag(v)


def test_a_metaclass_error_writes_no_instance():
    """The gate's flag is read before anything is written: the error
    propagates from the write and the node keeps no instance."""
    n = PreprocessingAI()
    with pytest.raises(LookupError, match="no __mro__ here"):
        ai_fields.set(n, "_preprocessing_instance", _MetaRaising())
    assert _get(n, "ain_pre_inst_set") == 0
    assert n._preprocessing_instance is None


# ── PlainAI._script_instance and the focus flags ──────────────────────────

class _Leaf:
    """A picklable script instance with GotFocus only."""

    def GotFocus(self):
        pass


def _focus(node):
    return _get(node, "ain_focus_got"), _get(node, "ain_focus_lost")


def test_script_instance_is_a_slot_not_a_descriptor():
    """C runtime phase 2 Task 17: the script instance is a Python-object
    slot in the node's instance dict, written by C (SetScriptInstance,
    SetScriptModule), the record holding its flags."""
    assert not any("_script_instance" in vars(k) for k in PlainAI.__mro__)


def test_script_instance_lives_in_the_row():
    n = PlainAI()
    assert n._script_instance is None
    assert n.__dict__["_script_instance"] is None  # owned-guard: the slot
    assert _get(n, "ain_script_inst_set") == 0
    assert _get(n, "ain_script_inst_addr") == 0
    assert _focus(n) == (NONE, NONE)
    leaf = _Leaf()
    n.SetScriptInstance(leaf)
    assert n._script_instance is leaf
    assert n.__dict__["_script_instance"] is leaf  # owned-guard: the slot
    assert _get(n, "ain_script_inst_set") == 1
    assert _get(n, "ain_script_inst_addr") == id(leaf)
    assert _focus(n) == (CLASS, NONE)
    ai_fields.set(n, "_script_instance", None)
    assert n._script_instance is None
    assert "_script_instance_keep" not in n.__dict__
    assert _get(n, "ain_script_inst_set") == 0
    assert _focus(n) == (NONE, NONE)


def test_the_lazy_data_bag_asks():
    n = PlainAI()
    bag = n.GetScriptInstance()
    assert type(bag) is _AIScriptInstance
    assert _get(n, "ain_script_inst_addr") == id(bag)
    assert _focus(n) == (ASK, ASK)


def test_a_falsy_script_instance_is_present():
    class Falsy(_Leaf):
        def __bool__(self):
            return False
    n = PlainAI()
    f = Falsy()
    ai_fields.set(n, "_script_instance", f)
    assert n._script_instance is f
    assert _get(n, "ain_script_inst_set") == 1
    assert _focus(n) == (ASK, ASK)


def test_the_preprocessing_instance_sets_the_focus_flags():
    n = PreprocessingAI()
    assert _focus(n) == (NONE, NONE)

    class Pre:
        def LostFocus(self):
            pass
    ai_fields.set(n, "_preprocessing_instance", Pre())
    assert _focus(n) == (NONE, CLASS)
    ai_fields.set(n, "_preprocessing_instance", None)
    assert _focus(n) == (NONE, NONE)


def test_the_script_instance_wins_over_the_preprocessing_instance():
    """A node with both fields (a mod's multiple inheritance): the focus
    instance is `_script_instance` when not None, else
    `_preprocessing_instance`, recomputed on a write of either."""
    class Both(PlainAI, PreprocessingAI):
        pass

    class Pre:
        def LostFocus(self):
            pass
    n = Both()
    ai_fields.set(n, "_preprocessing_instance", Pre())
    assert _focus(n) == (NONE, CLASS)
    ai_fields.set(n, "_script_instance", _Leaf())
    assert _focus(n) == (CLASS, NONE)
    ai_fields.set(n, "_preprocessing_instance", None)
    assert _focus(n) == (CLASS, NONE)
    ai_fields.set(n, "_preprocessing_instance", Pre())
    assert _focus(n) == (CLASS, NONE)
    ai_fields.set(n, "_script_instance", None)
    assert _focus(n) == (NONE, CLASS)


def test_reset_reads_the_script_instance_attribute():
    """`Reset` keeps its `or`: a falsy script instance falls through to the
    preprocessing instance (none on a PlainAI)."""
    class Counting:
        resets = 0

        def Reset(self):
            Counting.resets += 1
    n = PlainAI()
    ai_fields.set(n, "_script_instance", Counting())
    n.Reset()
    assert Counting.resets == 1


def test_forget_rows_hands_the_script_instance_back():
    n = PlainAI()
    leaf = _Leaf()
    ai_fields.set(n, "_script_instance", leaf)
    nc.forget_rows()
    assert n.__dict__["_script_instance"] is leaf  # owned-guard: the hand-back
    assert "_script_instance_keep" not in n.__dict__


def test_a_pickle_carries_the_script_instance():
    n = PlainAI()
    ai_fields.set(n, "_script_instance", _Leaf())
    m = pickle.loads(pickle.dumps(n))
    assert type(m._script_instance) is _Leaf
    assert _get(m, "ain_script_inst_set") == 1
    assert _get(m, "ain_script_inst_addr") == id(m._script_instance)
    assert _focus(m) == (CLASS, NONE)


def test_an_off_main_write_is_refused():
    """AB-2 (C runtime phase 2 Task 17): an off-main write of a node is
    refused, RuntimeError, nothing written (the descriptor used to queue
    it)."""
    n = PlainAI()
    leaf = _Leaf()
    errors = []

    def write():
        try:
            n.SetScriptInstance(leaf)
        except RuntimeError as e:
            errors.append(e)
    t = threading.Thread(target=write)
    t.start()
    t.join()
    assert len(errors) == 1 and "main thread" in str(errors[0])
    nc.drain()
    assert _get(n, "ain_script_inst_set") == 0
    assert n._script_instance is None


# ── TGCondition._active ───────────────────────────────────────────────────

def test_active_is_a_record_member():
    assert not any("_active" in vars(k) for k in TGCondition.__mro__)
    assert ai_fields.get(TGCondition(), "_active") is False


def test_active_lives_in_the_row():
    c = TGCondition()
    assert ai_fields.get(c, "_active") is False and c.IsActive() == 0
    assert "_active" not in c.__dict__  # owned-guard: a member
    assert _get(c, "cond_active") == 0
    c.SetActive()
    assert ai_fields.get(c, "_active") is True and c.IsActive() == 1
    assert _get(c, "cond_active") == 1
    c.SetInactive()
    assert ai_fields.get(c, "_active") is False
    assert _get(c, "cond_active") == 0


# ── ConditionScript._instance ─────────────────────────────────────────────

class _CondInst:
    def __init__(self, cond=None):
        self.activations = 0

    def Activate(self):
        self.activations += 1


def _cond_flags(c):
    return (_get(c, "cond_inst_set"), _get(c, "cond_inst_addr"),
            _get(c, "cond_inst_activate"), _get(c, "cond_inst_deactivate"))


def test_instance_is_a_slot_not_a_descriptor():
    assert not any("_instance" in vars(k) for k in ConditionScript.__mro__)


def test_instance_lives_in_the_row():
    c = ConditionScript()
    assert c._instance is None and c.GetConditionScript() is None
    assert c.__dict__["_instance"] is None  # owned-guard: the slot
    assert _cond_flags(c) == (0, 0, NONE, NONE)
    inst = _CondInst()
    ai_fields.set(c, "_instance", inst)
    assert c._instance is inst and c.GetConditionScript() is inst
    assert c.__dict__["_instance"] is inst  # owned-guard: the slot
    assert _cond_flags(c) == (1, id(inst), CLASS, NONE)
    c.SetActive()
    assert inst.activations == 1
    ai_fields.set(c, "_instance", None)
    assert _cond_flags(c) == (0, 0, NONE, NONE)


def test_a_truthiness_class_asks():
    """`ConditionScript.SetActive` tests `if self._instance`: a `__len__`
    instance asks Python for both flags."""
    class Sized(_CondInst):
        def __len__(self):
            return 0
    c = ConditionScript()
    ai_fields.set(c, "_instance", Sized())
    assert _cond_flags(c)[2:] == (ASK, ASK)
    c.SetActive()
    assert c._instance.activations == 0        # falsy: never forwarded


def test_a_pickle_carries_the_condition_state():
    c = ConditionScript()
    ai_fields.set(c, "_instance", _CondInst())
    c.SetActive()
    d = pickle.loads(pickle.dumps(c))
    assert type(d._instance) is _CondInst
    assert ai_fields.get(d, "_active") is True and _get(d, "cond_active") == 1
    assert _cond_flags(d) == (1, id(d._instance), CLASS, NONE)
