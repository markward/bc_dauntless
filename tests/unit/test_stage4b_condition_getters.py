"""Stage 4b Task 5: ShipSubsystem.GetMaxCondition, GetConditionPercentage and
IsDisabled are C method descriptors.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.3 (the Condition row). The three are fixed-function C
getters (native/src/host/methods/subsystem.def); their frozen bodies'
(tests/helpers/oracle_app_getters.py ``CONDITION_GETTERS``) outcomes are
recorded in tests/fixtures/getter_vectors.json.gz (tests/helpers/
answer_stream.py) and the differential holds the C to them in the four
modes of test_stage4b_row_getters (configured; pre-configure; row-less;
deferred: built before configure(), then configured).

GetMaxCondition asks the property ``prop.GetMaxCondition()`` as the body
did: any Exception from that call reads as no property max, and
``float(pm)`` is outside the try (a non-numeric max raises). Since C runtime
phase 2 Task 7 a property template is a native object, and the C getter --
native code -- reads its value through the template's own C function (the
data bag's exact value), never by attribute: a patch or subclass override of
the PROPERTY's GetMaxCondition changes Python callers only (programme spec
§3.2). A `_property` that is no template (a test double) is asked by
attribute. Since C runtime phase 2 Task 9 the subsystem is a native object
too: GetConditionPercentage reads GetMaxCondition's C function (a patch or
a subclass override of it changes Python callers only), every value is the
record's (no dict path), and WeaponSystem.IsDisabled is a C method (its
aggregate over the children, methods/weapon.def).
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import math
import operator

import pytest

import _dauntless_host as _h

from engine.appc import c_getters
from engine.appc import native_combat as nc
from engine.appc.properties import SubsystemProperty, TGModelProperty
from engine.appc.subsystems import (
    PoweredSubsystem, SensorSubsystem, ShipSubsystem)
from tests.helpers import answer_stream as ans
from tests.helpers import oracle_app_getters as oracle
from tests.helpers.rowless import forget_row
from tests.unit.test_stage4a_getter_differential import (
    _definer, _engine_classes, _import_engine, _recorded_classes)
from tests.unit.test_stage4b_row_getters import (
    _MODES, _build, _outcome, _python_calls, _stale_handle)

_NAMES = ("GetMaxCondition", "GetConditionPercentage", "IsDisabled")
_NAN = float("nan")
_INF = float("inf")


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen bodies' recorded outcomes, one stream per test."""
    yield from ans.stream(request, "getter", "getter")


def _assert_same(obj, name, where):
    py = ans.want(name, lambda: _outcome(oracle.CONDITION_GETTERS[name], obj))
    got = None
    for how, call in (("method", operator.methodcaller(name)),
                      ("bound", lambda o: getattr(o, name)()),
                      ("unbound", lambda o: getattr(ShipSubsystem, name)(o))):
        c = _outcome(call, obj)
        assert ans.canon(c) == py, (where, name, how, c, py)
        if got is None:
            got = c
    return got


def _assert_all(obj, where):
    return [_assert_same(obj, n, where) for n in _NAMES]


# ── the table ───────────────────────────────────────────────────────────────

def test_the_fixed_table_lists_the_three_condition_getters():
    rows = {(q, m): reads for q, m, reads, _doc in c_getters.table()}
    for name in _NAMES:
        assert rows.get(("ShipSubsystem", name)) == \
            "fixed:ShipSubsystem.%s" % name


@pytest.mark.parametrize("name", _NAMES)
def test_each_is_a_fixed_c_descriptor_and_its_body_is_gone(name):
    d = ShipSubsystem.__dict__[name]
    assert type(d).__name__ == "method_descriptor", d
    gid = "fixed:ShipSubsystem.%s" % name
    assert _h.method_getter_target(d) == (ShipSubsystem, name, gid)
    assert (ShipSubsystem, name, gid) in c_getters.INSTALLED
    assert d.__doc__


def test_only_weapon_system_overrides_one_and_it_is_c_too():
    _import_engine()
    from engine.appc.weapon_subsystems import WeaponSystem
    seen = set()
    for name in _NAMES:
        installed = ShipSubsystem.__dict__[name]
        classes = _engine_classes(ShipSubsystem)
        assert len(classes) >= 10, classes
        for cls in classes:
            definer = _definer(cls, name)
            if definer is not ShipSubsystem:
                seen.add((definer, name))
                continue
            assert getattr(cls, name) is installed, (cls, name)
    assert seen == {(WeaponSystem, "IsDisabled")}
    assert type(WeaponSystem.__dict__["IsDisabled"]).__name__ == \
        "method_descriptor"


# ── the differential, in the four modes ─────────────────────────────────────

# What the property's data bag holds for MaxCondition (_UNSET: never set).
class _Unset:
    def __repr__(self):
        return "UNSET"


_UNSET = _Unset()
_PMS = (_UNSET, 300.0, 300, 0.0, 0, -5.0, _NAN, -_NAN, _INF, -_INF, True,
        False, 1e-320, "250", "abc", 10 ** 400, None)
_SUB_STATES = (  # (_max_condition, _condition, _disabled_percentage)
    (100.0, 50.0, 0.5), (100.0, 150.0, 0.5), (100.0, _NAN, 0.25),
    (100.0, 25.0, 0.25), (100.0, -0.0, 0.0), (0.0, 5.0, 0.5),
    (-1.0, -2.0, 0.5), (_NAN, 1.0, 0.5), (1e-300, 1e-300, _NAN),
    (_INF, 3.0, 0.5), (100.0, _INF, 0.5), (5, 2, 0.5), (True, 0.5, 0.5))
_CLASSES = (ShipSubsystem, PoweredSubsystem, SensorSubsystem)


def _subsystem(cls, prop, state):
    s = cls("Sub")
    _tv = state; _sm.put(s, _max_condition=_tv[0]); _sm.put(s, _condition=_tv[1]); _sm.put(s, _disabled_percentage=_tv[2])
    if prop is not None:
        s.SetProperty(prop)
    return s


def _prop(pm):
    p = SubsystemProperty("Prop")
    if pm is not _UNSET:
        p.SetMaxCondition(pm)
    return p


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("pm", _PMS, ids=repr)
def test_every_mode_and_property_max(mode, pm, monkeypatch):
    def make():
        out = []
        for i, state in enumerate(_SUB_STATES):
            cls = _CLASSES[i % len(_CLASSES)]
            out.append(_subsystem(cls, _prop(pm), state))
        return out
    objs = _build(mode, monkeypatch, make)
    for o in objs:
        # The record holds it in every mode (a row, else the parked record).
        assert "_condition" not in vars(o)  # owned-guard: the record owns it
        _assert_all(o, (mode, pm, type(o).__name__))


@pytest.mark.parametrize("mode", _MODES)
def test_no_property(mode, monkeypatch):
    def make():
        return [_subsystem(_CLASSES[i % 3], None, st)
                for i, st in enumerate(_SUB_STATES)]
    for o in _build(mode, monkeypatch, make):
        assert _sm.get(o, '_property') is None
        _assert_all(o, (mode, "no property"))


def test_a_row_flagged_unrepresentable_max_raises_as_float_does():
    """A non-numeric MaxCondition: the Property row holds it neutral with
    MaxCondition_ok 0; the body's float(pm), outside the try, raises."""
    for pm, exc in (("abc", ValueError), (10 ** 400, OverflowError),
                    ([1], TypeError)):
        p = _prop(pm)
        s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
        assert _h.combat_dump(handle_of(p))["MaxCondition_ok"] == 0
        for name in ("GetMaxCondition", "GetConditionPercentage"):
            got = _assert_same(s, name, pm)
            assert got[:2] == ("raise", exc), got
        assert s.IsDisabled() == 1  # 50 <= 0.5 x 100


# (test_a_max_the_row_does_not_hold_is_the_bags retired, T20 slice 20-G5b:
# its stale Property row was made by the deleted generic combat_set_f, "a
# write the engine never makes: every SetMaxCondition pushes"; no writer
# makes the row disagree with the bag, so the case is unreachable.)


def test_a_subsystem_row_whose_property_has_none():
    """The property never got a row (or lost it): the bag answers."""
    p = _prop(250.0)
    s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
    forget_row(p)
    _assert_all(s, "row-less property")
    assert s.GetMaxCondition() == 250.0


# ── the property call: Python's, wherever it could differ ───────────────────

class _Halt(BaseException):
    pass


def _fake(fn):
    class Fake:
        def GetMaxCondition(self):
            return fn()
    return Fake()


def _raise(e):
    def f():
        raise e
    return f


@pytest.mark.parametrize("fn", [
    lambda: 500.0, lambda: 7, lambda: None, lambda: _NAN, lambda: -3.0,
    lambda: "12.5", lambda: "nope", lambda: object(), lambda: 10 ** 400,
    _raise(ValueError("v")), _raise(AttributeError("a")),
    _raise(ZeroDivisionError("z")), _raise(StopIteration()),
], ids=lambda f: getattr(f, "__name__", "fn"))
@pytest.mark.parametrize("mode", _MODES)
def test_a_fake_property_is_called(mode, fn, monkeypatch):
    def make():
        return [_subsystem(ShipSubsystem, None, st) for st in _SUB_STATES[:6]]
    for o in _build(mode, monkeypatch, make):
        _sm.put(o, _property=_fake(fn))  # a fake template: -2, kept
        _assert_all(o, (mode, fn))


def test_a_base_exception_from_the_property_propagates():
    """`except Exception` does not catch a BaseException-only type."""
    s = _subsystem(ShipSubsystem, None, (100.0, 50.0, 0.5))
    _sm.put(s, _property=_fake(_raise(_Halt("stop"))))
    for fn in (oracle.ShipSubsystem_GetMaxCondition,
               oracle.ShipSubsystem_GetConditionPercentage,
               ShipSubsystem.GetMaxCondition,
               ShipSubsystem.GetConditionPercentage,
               operator.methodcaller("GetMaxCondition")):
        with pytest.raises(_Halt):
            fn(s)
    assert s.IsDisabled() == 1  # reads _max_condition only: 50 <= 50


def test_the_exception_is_cleared_after_it_is_caught():
    s = _subsystem(ShipSubsystem, None, (100.0, 50.0, 0.5))
    _sm.put(s, _property=_fake(_raise(KeyError("k"))))
    assert s.GetMaxCondition() == 100.0
    import sys
    assert sys.exc_info() == (None, None, None)


def test_a_property_override_or_patch_reaches_python_callers_only(
        monkeypatch):
    """The template's value is read by its C function (C runtime phase 2
    Task 7): a class that overrides GetMaxCondition, a catch-all of its own,
    an instance attribute of the name, a patch of the class's method or of
    the bag's __getattr__ -- each changes what a Python caller gets, never
    what the C getter (native code) reads."""
    class OwnMax(SubsystemProperty):
        def GetMaxCondition(self):
            return 77.0

    class OwnGetattr(SubsystemProperty):
        def __getattr__(self, attr):
            if attr == "GetMaxCondition":
                return lambda: 66.0
            return SubsystemProperty.__getattr__(self, attr)

    def plain(p):
        pass

    def own_attr(p):
        p.GetMaxCondition = lambda: 22.0
    for cls, mutate, python in ((OwnMax, plain, 77.0),
                                (OwnGetattr, plain, 300.0),
                                (SubsystemProperty, own_attr, 22.0)):
        p = cls("P")
        p.SetMaxCondition(300.0)
        s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
        mutate(p)
        assert p.GetMaxCondition() == python, (cls, mutate)
        assert s.GetMaxCondition() == 300.0, (cls, mutate)
        _assert_all(s, (cls.__name__, mutate.__name__))
    p = _prop(300.0)
    s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
    monkeypatch.setattr(SubsystemProperty, "GetMaxCondition",
                        lambda self, *a: 123.0)
    real = TGModelProperty.__getattr__
    monkeypatch.setattr(TGModelProperty, "__getattr__",
                        lambda self, attr: (lambda *a: 456.0)
                        if attr.startswith("Get") else real(self, attr))
    assert p.GetMaxCondition() == 123.0
    assert s.GetMaxCondition() == 300.0
    _assert_all(s, "patched")


def test_a_property_without_a_bag_reads_none():
    """A template whose instance-dict mapping was never made (nothing set
    through the bag) reads None: the subsystem's own max."""
    p = SubsystemProperty("P")
    assert "_bag" not in vars(p)
    s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
    assert s.GetMaxCondition() == 100.0
    _assert_all(s, "no bag")


def test_float_runs_python_where_the_body_ran_it():
    """`float(pm)` twice for a value with __float__ (the body's two calls);
    once for a value float() refuses; never for None."""
    calls = []

    class F:
        def __init__(self, v):
            self.v = v

        def __float__(self):
            calls.append(self.v)
            return self.v
    for v, n in ((5.0, 2), (-1.0, 1), (_NAN, 1)):
        for fn in (oracle.ShipSubsystem_GetMaxCondition,
                   ShipSubsystem.GetMaxCondition):
            calls.clear()
            s = _subsystem(ShipSubsystem, None, (100.0, 50.0, 0.5))
            _sm.put(s, _property=_fake(lambda: F(v)))
            r = fn(s)
            assert len(calls) == n, (fn, v, calls)
            assert float.hex(r) == float.hex(v if n == 2 else 100.0)


def test_an_exact_float_max_is_returned_as_is():
    """`float(pm)` of an exact float is pm itself: the same object."""
    pm = 1234.5
    s = _subsystem(ShipSubsystem, None, (100.0, 50.0, 0.5))
    _sm.put(s, _property=_fake(lambda: pm))
    assert oracle.ShipSubsystem_GetMaxCondition(s) is pm
    assert s.GetMaxCondition() is pm


# ── GetConditionPercentage reads GetMaxCondition's C function ──────────────

@pytest.mark.parametrize("mx", [500.0, 50, 0, -0.0, -5.0, _NAN, _INF, True,
                                "x", None, 2 ** 70])
def test_a_subclass_overriding_get_max_condition_is_not_used(mx, monkeypatch):
    """C runtime phase 2 Task 9 (programme spec §3.2): the percentage is
    native code; an override of GetMaxCondition changes Python callers
    only."""
    class Own(ShipSubsystem):
        def GetMaxCondition(self):
            return mx
    for mode in ("configured", "rowless"):
        s = Own("Own")
        _sm.put(s, _max_condition=100.0, _condition=75.0)
        if mode == "rowless":
            forget_row(s)
        _assert_same(s, "GetConditionPercentage", (mx, mode))
        assert s.GetConditionPercentage() == 0.75
    s = ShipSubsystem("Inst")
    _sm.put(s, _max_condition=100.0, _condition=75.0)
    s.GetMaxCondition = lambda: mx
    _assert_same(s, "GetConditionPercentage", ("instance", mx))
    assert s.GetConditionPercentage() == 0.75


def test_a_class_patch_of_get_max_condition_reaches_python_callers_only(
        monkeypatch):
    s = _subsystem(ShipSubsystem, None, (100.0, 50.0, 0.5))
    assert s.GetConditionPercentage() == 0.5
    monkeypatch.setattr(ShipSubsystem, "GetMaxCondition", lambda self: 200.0)
    assert s.GetMaxCondition() == 200.0
    assert s.GetConditionPercentage() == 0.5
    monkeypatch.undo()
    assert s.GetConditionPercentage() == 0.5


def test_the_nan_clamp_is_pythons():
    """max(0.0, min(1.0, nan)): `nan < 1.0` is False, so min is 1.0, and
    max(0.0, 1.0) is 1.0 -- a NaN condition reads full."""
    s = _subsystem(ShipSubsystem, None, (100.0, _NAN, 0.5))
    got = s.GetConditionPercentage()
    ans.hold("GetConditionPercentage", got,
             lambda: oracle.ShipSubsystem_GetConditionPercentage(s))
    assert float.hex(got) == float.hex(1.0)
    _sm.put(s, _condition=-0.0)
    assert float.hex(s.GetConditionPercentage()) == float.hex(0.0)
    _sm.put(s, _condition=150.0)
    assert float.hex(s.GetConditionPercentage()) == float.hex(1.0)
    _sm.put(s, _condition=12.5)
    assert float.hex(s.GetConditionPercentage()) == float.hex(0.125)


# ── bare and stale instances ────────────────────────────────────────────────

def test_every_inheriting_class_agrees_on_a_bare_instance():
    """`cls.__new__(cls)`: no row, never initialised. The C getters and the
    oracle read the record's defaults (C runtime phase 2 Task 9: a read
    allocates nothing and raises nothing)."""
    _import_engine()
    n = 0
    for cls in _recorded_classes(ShipSubsystem):
        o = cls.__new__(cls)
        for name in _NAMES:
            if _definer(cls, name) is not ShipSubsystem:
                continue
            out = _assert_same(o, name, cls.__qualname__)
            assert out[0] == "value", out
            n += 1
    assert n >= 30, n


def test_a_stale_handle_raises_with_no_dict_fallback():
    """A row freed behind a live subsystem (tests only): every getter
    refuses with ValueError, as the record's other readers do (C runtime
    phase 2 Task 9: there is no dict path to fall back to)."""
    o = ShipSubsystem.__new__(ShipSubsystem)
    stale = (nc._kind("Subsystem") << nc._KIND_SHIFT) | (1 << 40)
    native_set_handle(o, stale)
    for name in _NAMES:
        with pytest.raises(ValueError):
            getattr(o, name)()
    # A handle of another kind names no Subsystem row: the subsystem reads
    # its record's defaults, as a row-less one does.
    native_set_handle(o, -1)
    native_set_handle(o, _stale_handle())
    _assert_all(o, "foreign")


# A malformed handle cannot exist since the handle is the native base's
# int64 (C runtime phase 2 Task 5): -1 (none) is the one other value.
@pytest.mark.parametrize("nslot", [-1])
def test_a_malformed_nslot_does_what_the_descriptor_does(nslot):  # name kept: deep_pytest.txt (generated) lists it
    o = ShipSubsystem.__new__(ShipSubsystem)
    native_set_handle(o, nslot)
    o.__dict__.update(_property=None)
    _assert_all(o, repr(nslot))
    o.__dict__.update(_max_condition=10.0, _condition=2.0,  # owned-guard: fixture
                      _disabled_percentage=0.5)
    _assert_all(o, repr(nslot))


# ── WeaponSystem.IsDisabled stays Python and keeps winning ──────────────────

def test_weapon_system_is_disabled_is_the_python_override():
    from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem
    system = PhaserSystem("Phasers")
    # No children: its own condition, through ShipSubsystem.IsDisabled(self)
    # (an unbound call of the C descriptor).
    for state in _SUB_STATES:
        _sm.put(system, _max_condition=state[0], _condition=state[1],
                _disabled_percentage=state[2])
        ans.hold("IsDisabled", system.IsDisabled(),
                 lambda: oracle.ShipSubsystem_IsDisabled(system),
                 where=state)
    # Children: every child disabled, whatever its own condition.
    a, b = PhaserBank("A"), PhaserBank("B")
    _sm.put(system, _children=[a, b])
    _tv = 100.0, 0.0; _sm.put(system, _max_condition=_tv[0]); _sm.put(system, _condition=_tv[1])
    for ca, cb_, want in ((100.0, 100.0, 0), (0.0, 100.0, 0),
                          (0.0, 0.0, 1)):
        _tv = ca, cb_; _sm.put(a, _condition=_tv[0]); _sm.put(b, _condition=_tv[1])
        assert system.IsDisabled() == want
    _sm.put(system, _children=[])


# ── patching still steers Python callers ────────────────────────────────────

@pytest.mark.parametrize("name", _NAMES)
def test_an_assignment_on_the_class_steers_every_caller(name, monkeypatch):
    installed = ShipSubsystem.__dict__[name]
    s = _subsystem(SensorSubsystem, _prop(300.0), (100.0, 50.0, 0.5))
    marker = object()
    monkeypatch.setattr(ShipSubsystem, name, lambda self: marker)
    assert getattr(s, name)() is marker
    monkeypatch.undo()
    assert ShipSubsystem.__dict__[name] is installed
    _assert_same(s, name, "restored")


# ── the fast path runs no Python ────────────────────────────────────────────

@pytest.mark.parametrize("mode", _MODES)
def test_the_getters_run_no_python(mode, monkeypatch):
    """A property template's value (its C function), the owned scalars and
    GetConditionPercentage's own GetMaxCondition are all answered in C: no
    property __getattr__, no descriptor __get__ runs, in every mode (C
    runtime phase 2 Task 7: a template is native from its construction)."""
    props = []

    def make():
        props[:] = [_prop(300.0), _prop(_UNSET)]
        return [_subsystem(ShipSubsystem, props[0], (100.0, 50.0, 0.5)),
                _subsystem(SensorSubsystem, props[1], (80.0, 5.0, 0.25)),
                _subsystem(PoweredSubsystem, None, (80.0, 5.0, 0.25))]
    objs = _build(mode, monkeypatch, make)

    def calls():
        for o in objs:
            o.GetMaxCondition(), o.GetConditionPercentage(), o.IsDisabled()
    calls()
    seen = [n for n in _python_calls(calls)
            if not n.endswith("<locals>.calls")]
    assert seen == [], seen


# ── nothing of the property's Python is held (C runtime phase 2 Task 7) ─────
# Stage 4b's review fix 1 held TGModelProperty's own __getattr__ /
# _field_value (condition_register_property) to decide, per type, whether
# the bag could be read in C. The template's value is its C function's now:
# there is nothing to register, so nothing a patch made before the first
# call could poison.

def test_no_property_facts_are_registered():
    assert not hasattr(_h, "condition_register_property")
    assert not hasattr(c_getters, "register_property_template")
