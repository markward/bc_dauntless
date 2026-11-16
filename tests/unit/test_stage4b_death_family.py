"""Stage 4b Task 4: the death family is C++-owned; IsDead / IsDying /
GetLifeTime are C method descriptors.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.4. ``DamageableObject._dead``, ``_dying`` and
``_life_time`` are ``OwnedScalar(bool)``, ``OwnedScalar(bool)`` and
``OwnedScalar(float)`` (the Stage 3d ``_condition`` pattern): while the
object has a row and the mirror is on, the row is the only copy, so the C++
readers (fire_gates ``ship_dead``, the render feed's IsDying) see a write the
same tick. Accepted consequences [ours]: ``_dead`` reads back as a bool; a
value the row cannot hold (a string life time) raises TypeError at the
assignment.

``DamageableObject.IsDead`` / ``IsDying`` / ``GetLifeTime`` are fixed-function
C getters (``c_getters._fixed()``); their bodies are frozen in
tests/helpers/oracle_app_getters.py (``DEATH_GETTERS``) and the differential
compares them in the four modes of spec §2.2 (configured; pre-configure;
row-less; mirror off with a live row).
"""
import math
import operator

import pytest

import _dauntless_host as _h

from engine.appc import c_getters
from engine.appc import native_combat as nc
from engine.appc import objects
from engine.appc.objects import DamageableObject, LIFETIME_UNSET
from tests.helpers import oracle_app_getters as oracle
from tests.helpers.rowless import forget_row
from tests.unit.test_stage4a_getter_differential import (
    _definer, _engine_classes, _import_engine)
from tests.unit.test_stage4b_row_getters import (
    _MODES, _build, _outcome, _probe_classes, _python_calls, _same,
    _same_read, _stale_handle)

_NAMES = tuple(oracle.DEATH_GETTERS)
_FIELDS = ("_dead", "_dying", "_life_time")
_NAN = float("nan")
_T = objects.DYING_THRESHOLD
_LIVES = (LIFETIME_UNSET, _T, math.nextafter(_T, 0.0),
          math.nextafter(_T, math.inf), _NAN, -_NAN, math.inf, -math.inf,
          0.0, -0.0, 5.0, 5, True)


def _ship():
    from engine.appc.ships import ShipClass
    return ShipClass()


def _slot(o):
    return o.__dict__["_nslot"]


def _assert_same(obj, name, where):
    py = _outcome(oracle.DEATH_GETTERS[name], obj)
    got = None
    for how, call in (("method", operator.methodcaller(name)),
                      ("bound", lambda o: getattr(o, name)()),
                      ("unbound", lambda o: getattr(DamageableObject, name)(o))):
        c = _outcome(call, obj)
        assert _same(c, py), (where, name, how, c, py)
        if got is None:
            got = c
    return got


def _assert_all(obj, where):
    return [_assert_same(obj, n, where) for n in _NAMES]


# ── the table ───────────────────────────────────────────────────────────────

def test_the_fixed_table_lists_the_three_death_getters():
    rows = {(q, m): gid for _mod, q, m, gid, _doc in c_getters._fixed()}
    for name in _NAMES:
        assert rows.get(("DamageableObject", name)) == \
            "DamageableObject.%s" % name


@pytest.mark.parametrize("name", _NAMES)
def test_each_is_a_fixed_c_descriptor_and_its_body_is_gone(name):
    d = DamageableObject.__dict__[name]
    assert type(d).__name__ == "method_descriptor", d
    gid = "fixed:DamageableObject.%s" % name
    assert _h.method_getter_target(d) == (DamageableObject, name, gid)
    assert (DamageableObject, name, gid) in c_getters.INSTALLED
    assert d.__doc__


def test_no_engine_class_overrides_them():
    _import_engine()
    for name in _NAMES:
        installed = DamageableObject.__dict__[name]
        classes = _engine_classes(DamageableObject)
        assert len(classes) >= 3, classes
        for cls in classes:
            assert _definer(cls, name) is DamageableObject, (cls, name)
            assert getattr(cls, name) is installed


# ── ownership ───────────────────────────────────────────────────────────────

def test_the_three_fields_are_owned_scalars():
    kinds = {"_dead": bool, "_dying": bool, "_life_time": float}
    for f, t in kinds.items():
        d = vars(DamageableObject)[f]
        assert type(d) is nc.OwnedScalar, (f, d)
        assert d._type is t, (f, d._type)


def test_configured_the_row_holds_them_and_the_dict_does_not():
    assert nc._enabled
    s = _ship()
    for f in _FIELDS:
        assert f not in vars(s), f
    row = _h.combat_dump(_slot(s))
    assert (row["_dead"], row["_dying"]) == (0, 0)
    assert float(row["_life_time"]).hex() == LIFETIME_UNSET.hex()
    assert s._dead is False and s._dying is False
    assert s._life_time == LIFETIME_UNSET
    assert (s.IsDead(), s.IsDying(), s.GetLifeTime()) == (0, 0, LIFETIME_UNSET)


def test_a_write_reaches_the_row_and_reads_back_from_it():
    s = _ship()
    s._dead = 1
    assert s._dead is True                       # the row's bool [ours]
    assert _h.combat_dump(_slot(s))["_dead"] == 1
    s.SetDying(1)
    assert _h.combat_dump(_slot(s))["_dying"] == 1
    s.SetLifeTime(4)
    assert type(s._life_time) is float and s._life_time == 4.0
    assert float(_h.combat_dump(_slot(s))["_life_time"]) == 4.0
    assert (s.IsDead(), s.IsDying(), s.GetLifeTime()) == (1, 1, 4.0)
    for f in _FIELDS:
        assert f not in vars(s), f


def test_a_string_life_time_raises_as_an_owned_float_does():
    s = _ship()
    s.SetLifeTime(7.5)
    with pytest.raises(TypeError, match="_life_time cannot hold"):
        s._life_time = "x"
    assert s.GetLifeTime() == 7.5
    # SetLifeTime itself still drops what float() refuses (its own try,
    # unchanged): no raise, no change.
    s.SetLifeTime("x")
    assert s.GetLifeTime() == 7.5
    # Row-less, the same validation, before anything is stored.
    forget_row(s)
    with pytest.raises(TypeError, match="_life_time cannot hold"):
        s._life_time = "x"
    assert vars(s)["_life_time"] == 7.5  # owned-guard: handed back


def test_forget_rows_hands_the_row_values_back_exactly():
    a, b = _ship(), _ship()
    a._dead, a._dying, a._life_time = 2, 0, _NAN
    b._dead, b._dying, b._life_time = 0, [1], -0.0
    forget_row(a, b)
    da, db = vars(a), vars(b)
    assert (da["_dead"], da["_dying"]) == (True, False)  # owned-guard: handed back
    assert type(da["_dead"]) is bool and type(da["_dying"]) is bool  # owned-guard: handed back
    assert math.isnan(da["_life_time"])  # owned-guard: handed back
    assert (db["_dead"], db["_dying"]) == (False, True)  # owned-guard: handed back
    assert db["_life_time"].hex() == (-0.0).hex()  # owned-guard: handed back
    _assert_all(a, "rowless")
    _assert_all(b, "rowless")


# ── the C++ readers see a write the same tick ───────────────────────────────

def test_fire_gates_ship_dead_sees_each_write():
    import importlib
    import sys
    import App
    from engine.appc import weapon_subsystems as ws
    App.g_kModelPropertyManager.ClearLocalTemplates()
    ship = App.ShipClass_Create("DeathGates")
    mod = "ships.Hardpoints.galaxy"
    if mod in sys.modules:
        importlib.reload(sys.modules[mod])
    else:
        importlib.import_module(mod)
    sys.modules[mod].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    try:
        bank = ship._phaser_system._children[0]
        bank._parent_subsystem.TurnOn()
        bank._max_charge = 10.0
        bank._min_firing_charge = 1.0
        bank.SetChargeLevel(5.0)
        now = ws._game_time()
        assert bool(bank.CanFire())
        assert tuple(_h.combat_test_can_fire(_slot(bank), now))[0] is True
        ship.SetDead(1)
        assert tuple(_h.combat_test_can_fire(_slot(bank), now))[0] is False
        ship._dead = False
        assert tuple(_h.combat_test_can_fire(_slot(bank), now))[0] is True
    finally:
        App.g_kModelPropertyManager.ClearLocalTemplates()


@pytest.mark.parametrize("before", ["preconfigure", "mirror_off"])
def test_going_live_pushes_values_written_while_off(before, monkeypatch):
    """Final review (Task 4 deferred): a value written while the mirror is
    off sits in the dict; going live (native_combat._go_live -> resync)
    pushes it into the row, which then owns it (the dict loses it), and the
    C getters and the C++ readers return it. `_dead` feeds fire_gates'
    ship_dead, `_dying` / `_life_time` the render feed."""
    if before == "preconfigure":
        monkeypatch.setattr(nc, "_enabled", False)
    dead, dying, alive = _ship(), _ship(), _ship()
    for s in (dead, dying, alive):
        assert "_nslot" in vars(s)
    if before == "mirror_off":
        monkeypatch.setattr(nc, "_enabled", False)
    dead._dead = True
    dying.SetDying(1)
    dying.SetLifeTime(4.25)
    alive.SetLifeTime(_NAN)
    for s, f in ((dead, "_dead"), (dying, "_dying"), (dying, "_life_time"),
                 (alive, "_life_time")):
        assert f in vars(s), (s, f)  # owned-guard: written while off, in the dict
    nc._go_live()
    assert nc._enabled is True
    for s in (dead, dying, alive):
        for f in _FIELDS:
            assert f not in vars(s), (s, f)
    rows = [_h.combat_dump(_slot(s)) for s in (dead, dying, alive)]
    assert (rows[0]["_dead"], rows[0]["_dying"]) == (1, 0)
    assert (rows[1]["_dead"], rows[1]["_dying"]) == (0, 1)
    assert float(rows[1]["_life_time"]) == 4.25
    assert math.isnan(float(rows[2]["_life_time"]))
    assert (dead.IsDead(), dead.IsDying()) == (1, 0)
    assert (dying.IsDead(), dying.IsDying(), dying.GetLifeTime()) == (0, 1, 4.25)
    assert alive.IsDead() == 0 and math.isnan(alive.GetLifeTime())
    for s in (dead, dying, alive):
        _assert_all(s, ("went live", before))


def test_the_render_feed_sees_each_dying_write():
    s = _ship()

    def level():
        levels, fallback = _h.render_feed_running_levels(
            [(_slot(s), 0, 0.0)], {}, 0.0)
        assert fallback == []
        return dict(levels)[0]
    assert level() == 1.0
    s.SetDying(1)
    assert level() == 0.0
    s.SetDying(0)
    assert level() == 1.0
    s.SetLifeTime(_T)                       # at the threshold: not dying
    assert level() == 1.0
    s.SetLifeTime(math.nextafter(_T, 0.0))  # just below: dying
    assert level() == 0.0
    s._life_time = LIFETIME_UNSET
    assert level() == 1.0
    s._dead = True
    assert level() == 0.0


# ── the differential, in the four modes ─────────────────────────────────────

def _damageables():
    from engine.rocks.rock import RockClass
    return [DamageableObject(), _ship(), RockClass()]


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("life", _LIVES, ids=repr)
def test_every_mode_and_life_time(mode, life, monkeypatch):
    def make():
        out = []
        for dying in (False, True):
            for dead in (False, True, 0, 1):
                for o in _damageables():
                    o._dead, o._dying, o._life_time = dead, dying, life
                    out.append(o)
        return out
    for o in _build(mode, monkeypatch, make):
        if mode == "configured":
            for f in _FIELDS:
                assert f not in vars(o)  # owned-guard: the row owns it
        if mode in ("preconfigure", "rowless"):
            for f in _FIELDS:
                assert f in vars(o)  # owned-guard: the dict holds it
        _assert_all(o, (mode, life, type(o).__name__))


@pytest.mark.parametrize("enabled", [True, False])
def test_every_inheriting_class_agrees_on_a_bare_instance(enabled, monkeypatch):
    """`cls.__new__(cls)`: no row, nothing in the dict: the descriptor's
    AttributeError (TGObject has no __getattr__ since Stage 4d)."""
    _import_engine()
    monkeypatch.setattr(nc, "_enabled", enabled)
    n = 0
    for cls in _engine_classes(DamageableObject):
        o = cls.__new__(cls)
        for name in _NAMES:
            out = _assert_same(o, name, cls.__qualname__)
            assert out[:2] == ("raise", AttributeError), out
            n += 1
    assert n >= 9, n


def test_a_truthy_dying_never_reads_the_life_time():
    """`self._dying or self._life_time < ...`: short-circuited, so a missing
    _life_time raises nothing when _dying is truthy."""
    o = DamageableObject.__new__(DamageableObject)
    o.__dict__["_dying"] = True  # owned-guard: a row-less fixture
    assert _assert_same(o, "IsDying", "short")[:3] == ("value", "object", 1)
    o.__dict__["_dying"] = 0  # owned-guard: a row-less fixture
    got = _assert_same(o, "IsDying", "long")
    assert got[:3] == ("raise", AttributeError, "_life_time"), got


def test_truth_and_comparison_are_pythons():
    class Bad:
        def __bool__(self):
            raise ZeroDivisionError("bool")

    class Odd(float):
        def __lt__(self, other):
            return Bad()

    class Lt(float):
        def __lt__(self, other):
            return [1]
    for dead, dying, life in ((Bad(), False, 1.0), (False, Bad(), 1.0),
                              (False, 0, Odd(5.0)), (False, [], Lt(5e9)),
                              (False, (), 10 ** 400), (False, 0, -10 ** 400),
                              ([0], "", 3)):
        o = DamageableObject.__new__(DamageableObject)
        o.__dict__.update(_dead=dead, _dying=dying, _life_time=life)
        _assert_all(o, (dead, dying, life))


@pytest.mark.parametrize("threshold", [5.0, 5, _NAN, -math.inf, "x"])
def test_the_threshold_is_objects_global_at_call_time(threshold, monkeypatch):
    s = _ship()
    s._life_time = 7.0
    monkeypatch.setattr(objects, "DYING_THRESHOLD", threshold)
    monkeypatch.setattr(oracle, "DYING_THRESHOLD", threshold)
    _assert_same(s, "IsDying", threshold)


def test_a_deleted_threshold_is_a_name_error(monkeypatch):
    s = _ship()
    monkeypatch.delattr(objects, "DYING_THRESHOLD")
    monkeypatch.delattr(oracle, "DYING_THRESHOLD")
    got = _assert_same(s, "IsDying", "deleted")
    assert got[:2] == ("raise", NameError), got
    s._dying = True
    assert s.IsDying() == 1


@pytest.mark.parametrize("dict_value", [True, False])
@pytest.mark.parametrize("enabled", [True, False])
def test_a_stale_nslot_falls_back_to_the_dict(dict_value, enabled,
                                               monkeypatch):
    """A stale handle, the mirror on or off: the dict's value, else
    AttributeError (with the mirror off `_off_row` finds no live row)."""
    monkeypatch.setattr(nc, "_enabled", enabled)
    o = DamageableObject.__new__(DamageableObject)
    o.__dict__["_nslot"] = _stale_handle()
    if dict_value:
        o.__dict__.update(_dead=1, _dying=0, _life_time=3.5)
    outs = _assert_all(o, (enabled, dict_value))
    for got in outs:
        assert got[0] == ("value" if dict_value else "raise"), got


def test_every_owned_kind_with_a_stale_nslot_and_the_mirror_off(monkeypatch):
    """The owned-read family (Task 3's test entries) with a stale handle
    while the mirror is off: `_off_row` finds no live row, so the dict's
    value, else what the descriptor raises (or None, an optional point)."""
    monkeypatch.setattr(nc, "_enabled", False)
    ShipProbe, SubProbe, _cloak = _probe_classes()
    s = ShipProbe.__new__(ShipProbe)
    s.__dict__["_nslot"] = _stale_handle()
    for e in ("drift", "ang", "acceleration"):
        _same_read(s, e, "stale, off, empty")
    s.__dict__["_drift_velocity"] = None  # owned-guard: fixture
    s.__dict__["_acceleration"] = (4.0, 5.0, 6.0)  # owned-guard: fixture
    for e in ("drift", "acceleration"):
        _same_read(s, e, "stale, off, dict")
    b = SubProbe.__new__(SubProbe)
    b.__dict__["_nslot"] = _stale_handle()
    for e in ("condition", "destroyed"):
        assert _same_read(b, e, "stale, off, empty")[:2] == \
            ("raise", AttributeError)
    b.__dict__["_condition"] = 7  # owned-guard: fixture
    b.__dict__["_destroyed"] = 0  # owned-guard: fixture
    for e in ("condition", "destroyed"):
        assert _same_read(b, e, "stale, off, dict")[0] == "value"


@pytest.mark.parametrize("nslot", ["7", 2 ** 70, -1, True, 1.5, None])
def test_a_malformed_nslot_does_what_the_descriptor_does(nslot):
    o = DamageableObject.__new__(DamageableObject)
    o.__dict__["_nslot"] = nslot
    _assert_all(o, repr(nslot))
    o.__dict__.update(_dead=1, _dying=0, _life_time=3.5)
    _assert_all(o, repr(nslot))


# ── patching still steers Python callers ────────────────────────────────────

@pytest.mark.parametrize("name", _NAMES)
def test_an_assignment_on_the_class_steers_every_caller(name, monkeypatch):
    installed = DamageableObject.__dict__[name]
    s = _ship()
    marker = object()
    monkeypatch.setattr(DamageableObject, name, lambda self: marker)
    assert getattr(s, name)() is marker
    monkeypatch.undo()
    assert DamageableObject.__dict__[name] is installed
    _assert_same(s, name, "restored")


# ── the fast path runs no Python ────────────────────────────────────────────

@pytest.mark.parametrize("mode", _MODES)
def test_the_getters_run_no_descriptor_code(mode, monkeypatch):
    def make():
        a, b = _ship(), DamageableObject()
        b._dying, b._life_time = False, 2.0
        return [a, b]
    objs = _build(mode, monkeypatch, make)

    def calls():
        for o in objs:
            o.IsDead(), o.IsDying(), o.GetLifeTime()
    calls()
    seen = [n for n in _python_calls(calls)
            if not n.endswith("<locals>.calls")]
    assert seen == [], seen
