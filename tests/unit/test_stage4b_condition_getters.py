"""Stage 4b Task 5: ShipSubsystem.GetMaxCondition, GetConditionPercentage and
IsDisabled are C method descriptors.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.3 (the Condition row). The three are fixed-function C
getters (``c_getters._fixed()``); their bodies are frozen in
tests/helpers/oracle_app_getters.py (``CONDITION_GETTERS``) and the
differential compares them in the four modes of spec §2.2 (configured;
pre-configure; row-less; mirror off with a live row).

GetMaxCondition asks the property ``prop.GetMaxCondition()`` exactly as the
body did: any Exception from that call reads as no property max, and
``float(pm)`` is outside the try (a non-numeric max raises). The C getter
answers the stock property's data-bag read itself only where that is the
same answer (the type reads GetMaxCondition through TGModelProperty's
__getattr__, unchanged); a property class, instance or bag that could answer
differently is asked through Python. GetConditionPercentage asks
``self.GetMaxCondition()`` through the method (a subclass may override it).
WeaponSystem.IsDisabled stays a Python override and keeps winning.
"""
import math
import operator

import pytest

import _dauntless_host as _h

from engine.appc import c_getters
from engine.appc import native_combat as nc
from engine.appc.properties import SubsystemProperty, TGModelProperty
from engine.appc.subsystems import (
    PoweredSubsystem, SensorSubsystem, ShipSubsystem)
from tests.helpers import oracle_app_getters as oracle
from tests.helpers.rowless import forget_row
from tests.unit.test_stage4a_getter_differential import (
    _definer, _engine_classes, _import_engine)
from tests.unit.test_stage4b_row_getters import (
    _MODES, _build, _outcome, _python_calls, _same, _stale_handle)

_NAMES = tuple(oracle.CONDITION_GETTERS)
_NAN = float("nan")
_INF = float("inf")


def _assert_same(obj, name, where):
    py = _outcome(oracle.CONDITION_GETTERS[name], obj)
    got = None
    for how, call in (("method", operator.methodcaller(name)),
                      ("bound", lambda o: getattr(o, name)()),
                      ("unbound", lambda o: getattr(ShipSubsystem, name)(o))):
        c = _outcome(call, obj)
        assert _same(c, py), (where, name, how, c, py)
        if got is None:
            got = c
    return got


def _assert_all(obj, where):
    return [_assert_same(obj, n, where) for n in _NAMES]


# ── the table ───────────────────────────────────────────────────────────────

def test_the_fixed_table_lists_the_three_condition_getters():
    rows = {(q, m): gid for _mod, q, m, gid, _doc in c_getters._fixed()}
    for name in _NAMES:
        assert rows.get(("ShipSubsystem", name)) == "ShipSubsystem.%s" % name


@pytest.mark.parametrize("name", _NAMES)
def test_each_is_a_fixed_c_descriptor_and_its_body_is_gone(name):
    d = ShipSubsystem.__dict__[name]
    assert type(d).__name__ == "method_descriptor", d
    gid = "fixed:ShipSubsystem.%s" % name
    assert _h.method_getter_target(d) == (ShipSubsystem, name, gid)
    assert (ShipSubsystem, name, gid) in c_getters.INSTALLED
    assert d.__doc__


def test_only_weapon_system_overrides_one_and_it_stays_python():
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
    assert type(WeaponSystem.__dict__["IsDisabled"]).__name__ == "function"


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
    s._max_condition, s._condition, s._disabled_percentage = state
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
        if mode == "configured":
            assert "_condition" not in vars(o)  # owned-guard: the row owns it
        if mode in ("preconfigure", "rowless"):
            assert "_condition" in vars(o)  # owned-guard: the dict holds it
        _assert_all(o, (mode, pm, type(o).__name__))


@pytest.mark.parametrize("mode", _MODES)
def test_no_property(mode, monkeypatch):
    def make():
        return [_subsystem(_CLASSES[i % 3], None, st)
                for i, st in enumerate(_SUB_STATES)]
    for o in _build(mode, monkeypatch, make):
        assert o._property is None
        _assert_all(o, (mode, "no property"))


def test_a_row_flagged_unrepresentable_max_raises_as_float_does():
    """A non-numeric MaxCondition: the Property row holds it neutral with
    MaxCondition_ok 0; the body's float(pm), outside the try, raises."""
    for pm, exc in (("abc", ValueError), (10 ** 400, OverflowError),
                    ([1], TypeError)):
        p = _prop(pm)
        s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
        assert _h.combat_dump(p.__dict__["_nslot"])["MaxCondition_ok"] == 0
        for name in ("GetMaxCondition", "GetConditionPercentage"):
            got = _assert_same(s, name, pm)
            assert got[:2] == ("raise", exc), got
        assert s.IsDisabled() == 1  # 50 <= 0.5 x 100


def test_a_max_written_while_the_mirror_was_off_is_the_bags():
    """The Property row is not read: a SetMaxCondition while the mirror is
    off never reaches it (push_property tests `_enabled`), so the row is
    stale once the mirror is back on without a resync. The data bag is
    what the body read."""
    p = _prop(300.0)
    s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
    h = p.__dict__["_nslot"]
    nc._enabled = False
    try:
        p.SetMaxCondition(40.0)
    finally:
        nc._enabled = True
    assert float(_h.combat_dump(h)["MaxCondition"]) == 300.0   # stale row
    assert s.GetMaxCondition() == 40.0
    _assert_all(s, "stale row")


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
        o.__dict__["_property"] = _fake(fn)  # a fake template, not mirrored
        _assert_all(o, (mode, fn))


def test_a_base_exception_from_the_property_propagates():
    """`except Exception` does not catch a BaseException-only type."""
    s = _subsystem(ShipSubsystem, None, (100.0, 50.0, 0.5))
    s.__dict__["_property"] = _fake(_raise(_Halt("stop")))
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
    s.__dict__["_property"] = _fake(_raise(KeyError("k")))
    assert s.GetMaxCondition() == 100.0
    import sys
    assert sys.exc_info() == (None, None, None)


def test_property_classes_and_instances_that_answer_differently():
    """Each is asked through Python: a class that defines GetMaxCondition,
    `__getattr__` or `_field_value`; an instance attribute of those names;
    a bag that is a dict subclass, or missing; a property whose dict was
    never materialised."""
    class OwnMax(SubsystemProperty):
        def GetMaxCondition(self):
            return 77.0

    class OwnGetattr(SubsystemProperty):
        def __getattr__(self, attr):
            if attr == "GetMaxCondition":
                return lambda: 66.0
            return SubsystemProperty.__getattr__(self, attr)

    class OwnField(SubsystemProperty):
        def _field_value(self, field, args=()):
            return 55.0 if field == "MaxCondition" else None

    class ClassData(SubsystemProperty):
        _data = {("MaxCondition", ()): 44.0}

    class Bag(dict):
        def get(self, key, default=None):
            return 33.0

    def plain(p):
        pass

    def class_data(p):
        del p.__dict__["_data"]

    def own_attr(p):
        p.GetMaxCondition = lambda: 22.0

    def own_field_value(p):
        p._field_value = lambda field, args=(): 11.0

    def bag(p):
        p._data = Bag(p._data)

    def no_bag(p):
        del p._data
    cases = ((OwnMax, plain, 77.0), (OwnGetattr, plain, 66.0),
             (OwnField, plain, 55.0), (ClassData, class_data, 44.0),
             (SubsystemProperty, own_attr, 22.0),
             (SubsystemProperty, own_field_value, 11.0),
             (SubsystemProperty, bag, 33.0),
             (SubsystemProperty, no_bag, 100.0))
    for cls, mutate, want in cases:
        p = cls("P")
        if cls is not ClassData:
            p.SetMaxCondition(300.0)
        s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
        mutate(p)       # after SetProperty: the mirror's push reads the bag
        assert s.GetMaxCondition() == want, (cls, mutate, want)
        _assert_all(s, (cls.__name__, mutate.__name__))


def test_a_patched_property_getattr_is_followed_after_the_first_call(
        monkeypatch):
    """The data-bag read is used only while TGModelProperty.__getattr__ is
    the one it replicates (decided per type version): a class assignment
    after the first call changes the version, so the patch is called."""
    p = _prop(300.0)
    s = _subsystem(ShipSubsystem, p, (100.0, 50.0, 0.5))
    assert s.GetMaxCondition() == 300.0
    real = TGModelProperty.__getattr__

    def patched(self, attr):
        if attr == "GetMaxCondition":
            return lambda: 123.0
        return real(self, attr)
    monkeypatch.setattr(TGModelProperty, "__getattr__", patched)
    assert s.GetMaxCondition() == 123.0
    _assert_all(s, "patched")
    monkeypatch.undo()
    assert s.GetMaxCondition() == 300.0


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
            s.__dict__["_property"] = _fake(lambda: F(v))
            r = fn(s)
            assert len(calls) == n, (fn, v, calls)
            assert float.hex(r) == float.hex(v if n == 2 else 100.0)


def test_an_exact_float_max_is_returned_as_is():
    """`float(pm)` of an exact float is pm itself: the same object."""
    pm = 1234.5
    s = _subsystem(ShipSubsystem, None, (100.0, 50.0, 0.5))
    s.__dict__["_property"] = _fake(lambda: pm)
    assert oracle.ShipSubsystem_GetMaxCondition(s) is pm
    assert s.GetMaxCondition() is pm


# ── GetConditionPercentage asks GetMaxCondition through the method ──────────

@pytest.mark.parametrize("mx", [500.0, 50, 0, -0.0, -5.0, _NAN, _INF, True,
                                "x", None, 2 ** 70])
def test_a_subclass_overriding_get_max_condition_is_used(mx, monkeypatch):
    class Own(ShipSubsystem):
        def GetMaxCondition(self):
            return mx
    for mode in ("configured", "rowless"):
        s = Own("Own")
        s._condition = 75.0
        if mode == "rowless":
            forget_row(s)
        _assert_same(s, "GetConditionPercentage", (mx, mode))
    s = ShipSubsystem("Inst")
    s._condition = 75.0
    s.GetMaxCondition = lambda: mx
    _assert_same(s, "GetConditionPercentage", ("instance", mx))


def test_a_class_patch_of_get_max_condition_steers_the_percentage(
        monkeypatch):
    s = _subsystem(ShipSubsystem, None, (100.0, 50.0, 0.5))
    assert s.GetConditionPercentage() == 0.5
    monkeypatch.setattr(ShipSubsystem, "GetMaxCondition", lambda self: 200.0)
    assert s.GetConditionPercentage() == 0.25
    monkeypatch.undo()
    assert s.GetConditionPercentage() == 0.5


def test_the_nan_clamp_is_pythons():
    """max(0.0, min(1.0, nan)): `nan < 1.0` is False, so min is 1.0, and
    max(0.0, 1.0) is 1.0 -- a NaN condition reads full."""
    s = _subsystem(ShipSubsystem, None, (100.0, _NAN, 0.5))
    want = oracle.ShipSubsystem_GetConditionPercentage(s)
    assert float.hex(want) == float.hex(1.0)
    assert float.hex(s.GetConditionPercentage()) == float.hex(want)
    s._condition = -0.0
    assert float.hex(s.GetConditionPercentage()) == float.hex(0.0)
    s._condition = 150.0
    assert float.hex(s.GetConditionPercentage()) == float.hex(1.0)
    s._condition = 12.5
    assert float.hex(s.GetConditionPercentage()) == float.hex(0.125)


def test_python_operators_on_dict_held_values():
    """Values the dict may hold pre-configure (as given): Python's own
    comparison, division and multiplication run, in the body's order."""
    class Cmp(float):
        def __le__(self, other):
            return [] if other == 0 else [1]

    class Div(float):
        def __truediv__(self, other):
            return half

        def __lt__(self, other):
            return True
    half = Div(0.5)

    class Bad:
        def __le__(self, other):
            raise ZeroDivisionError("le")

    class Mul(float):
        def __mul__(self, other):
            return 1e9
    for mx, cond, dp in ((Cmp(10.0), 5.0, 0.5), (10.0, Div(5.0), 0.5),
                         (Bad(), 1.0, 0.5), (10.0, 1.0, Mul(0.5)),
                         (10 ** 400, 1.0, 0.5), (10.0, 10 ** 400, 0.5),
                         (3, 2, 1), (True, False, True), (0, 1, 1),
                         (10.0, "x", 0.5), (10.0, 1.0, "x")):
        o = ShipSubsystem.__new__(ShipSubsystem)
        o.__dict__.update(_property=None, _max_condition=mx,  # owned-guard: a row-less fixture
                          _condition=cond, _disabled_percentage=dp)
        _assert_all(o, (mx, cond, dp))


# ── bare and stale instances ────────────────────────────────────────────────

@pytest.mark.parametrize("enabled", [True, False])
def test_every_inheriting_class_agrees_on_a_bare_instance(enabled,
                                                          monkeypatch):
    """`cls.__new__(cls)`: no row and an empty dict. `_property` reads as
    its descriptor (a NativeField has no __get__), whose GetMaxCondition
    lookup raises AttributeError, caught: then `_max_condition`'s
    AttributeError."""
    _import_engine()
    monkeypatch.setattr(nc, "_enabled", enabled)
    n = 0
    for cls in _engine_classes(ShipSubsystem):
        o = cls.__new__(cls)
        for name in _NAMES:
            if _definer(cls, name) is not ShipSubsystem:
                continue
            out = _assert_same(o, name, cls.__qualname__)
            assert out[:2] == ("raise", AttributeError), out
            n += 1
    assert n >= 30, n


@pytest.mark.parametrize("dict_value", [True, False])
@pytest.mark.parametrize("enabled", [True, False])
def test_a_stale_nslot_falls_back_to_the_dict(dict_value, enabled,
                                               monkeypatch):
    monkeypatch.setattr(nc, "_enabled", enabled)
    o = ShipSubsystem.__new__(ShipSubsystem)
    o.__dict__["_nslot"] = _stale_handle()
    o.__dict__["_property"] = None
    if dict_value:
        o.__dict__.update(_max_condition=10.0, _condition=2.0,  # owned-guard: a stale-row fixture
                          _disabled_percentage=0.5)
    for got in _assert_all(o, (enabled, dict_value)):
        assert got[0] == ("value" if dict_value else "raise"), got


@pytest.mark.parametrize("nslot", ["7", 2 ** 70, -1, True, 1.5, None])
def test_a_malformed_nslot_does_what_the_descriptor_does(nslot):
    o = ShipSubsystem.__new__(ShipSubsystem)
    o.__dict__.update(_nslot=nslot, _property=None)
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
        system._max_condition, system._condition, \
            system._disabled_percentage = state
        assert system.IsDisabled() == \
            oracle.ShipSubsystem_IsDisabled(system), state
    # Children: every child disabled, whatever its own condition.
    a, b = PhaserBank("A"), PhaserBank("B")
    system._children = [a, b]
    system._max_condition, system._condition = 100.0, 0.0
    for ca, cb_, want in ((100.0, 100.0, 0), (0.0, 100.0, 0),
                          (0.0, 0.0, 1)):
        a._condition, b._condition = ca, cb_
        assert system.IsDisabled() == want
    system._children = []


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
    """A stock property's bag, the owned scalars and GetConditionPercentage's
    own GetMaxCondition are all answered in C: no property __getattr__, no
    descriptor __get__ runs. Pre-configure the property never registered
    (its holder's push is what registers it), so its instance dict was never
    built: the bag is not read in C (the 4a rule: an unbuilt dict takes the
    generic path, exact and slower), and the property is asked through
    Python. Touching the dict (`vars`) makes it C there too."""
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
    if mode == "preconfigure":
        assert set(seen) == {"TGModelProperty.__getattr__",
                             "TGModelProperty.__getattr__.<locals>.getter",
                             "TGModelProperty._field_value",
                             "_hashable_key"}, seen
        for p in props:
            vars(p)
        seen = [n for n in _python_calls(calls)
                if not n.endswith("<locals>.calls")]
    assert seen == [], seen


# ── a property __getattr__ patched before the first call (review fix 1) ─────
# The bag read's facts (TGModelProperty's own __getattr__ / _field_value) are
# static in the host module, so each case runs in a fresh process. A patch in
# place before the first condition-getter call must be CALLED (the body
# called it), never an error; undoing it returns to the C bag read.

_PATCH_FIRST_PROBE = """
    import sys
    import _dauntless_host as h
    if {skip_registration}:
        # No eager registration: the facts are resolved lazily, at the
        # first call, while the patch stands (and so are not the engine's).
        h.condition_register_property = lambda cls: None
    from engine.appc.properties import SubsystemProperty, TGModelProperty
    from engine.appc.subsystems import ShipSubsystem
    from tests.helpers import oracle_app_getters as oracle

    real = TGModelProperty.__getattr__
    seen = []

    def wrapped(self, attr):
        seen.append(attr)
        return real(self, attr)
    TGModelProperty.__getattr__ = wrapped
    p = SubsystemProperty("P")
    p.SetMaxCondition(300.0)
    s = ShipSubsystem("S")
    s._max_condition, s._condition, s._disabled_percentage = 100.0, 30.0, 0.5
    s.SetProperty(p)
    vars(p)
    for name, body in sorted(oracle.CONDITION_GETTERS.items()):
        want = body(s)
        del seen[:]
        got = getattr(s, name)()
        assert type(got) is type(want) and repr(got) == repr(want), \\
            (name, got, want)
        if name != "IsDisabled":
            assert seen == ["GetMaxCondition"], (name, seen)   # the patch ran
    TGModelProperty.__getattr__ = real
    calls = []

    def prof(frame, event, arg):
        if event == "call":
            calls.append(frame.f_code.co_qualname)
    s.GetMaxCondition()
    sys.setprofile(prof)
    try:
        got = (s.GetMaxCondition(), s.GetConditionPercentage())
    finally:
        sys.setprofile(None)
    assert got == (300.0, 0.1), got
    assert calls == [], calls        # back on the C bag read
    print("OK")
"""


@pytest.mark.parametrize("skip_registration", [False, True],
                         ids=["registered", "lazy"])
def test_a_property_getattr_patched_before_the_first_call(skip_registration):
    from tests.unit.test_c_getters import _run_isolated
    r = _run_isolated(_PATCH_FIRST_PROBE.format(
        skip_registration=skip_registration))
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), \
        (r.stdout[-2000:], r.stderr[-4000:])
