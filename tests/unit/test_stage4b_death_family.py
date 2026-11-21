"""Stage 4b Task 4: the death family is C++-owned; IsDead / IsDying /
GetLifeTime are C method descriptors. Since C runtime phase 2 Task 8 the
three values are members of the object's NATIVE RECORD
(native/src/host/objects_native.h: its row, or the parked record while it
has none), not owned descriptors: the descriptor-era tests (the owned
scalars, the dict copies a row-less object kept, the hand-back, the
TypeError on a value the row cannot hold, a stale handle's dict fallback,
the exotic stored values) are retired with the descriptors; the modes'
differential, the C++ readers and the threshold rule stay.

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
C getters (native/src/host/methods/object.def); their bodies are frozen in
tests/helpers/oracle_app_getters.py (``DEATH_GETTERS``) and the differential
compares them in the four modes of spec §2.2 (configured; pre-configure;
row-less; deferred: built before configure(), then configured).
"""
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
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
from tests.helpers import obj_members  # noqa: E402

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
    return handle_of(o)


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
    rows = {(q, m): reads for q, m, reads, _doc in c_getters.table()}
    for name in _NAMES:
        assert rows.get(("DamageableObject", name)) == \
            "fixed:DamageableObject.%s" % name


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

def test_configured_the_row_holds_them_and_the_dict_does_not():
    assert nc._enabled
    s = _ship()
    for f in _FIELDS:
        assert f not in vars(s), f
    row = _h.combat_dump(_slot(s))
    assert (row["_dead"], row["_dying"]) == (0, 0)
    assert float(row["_life_time"]).hex() == LIFETIME_UNSET.hex()
    assert obj_members.get(s, "_dead") is False and obj_members.get(s, "_dying") is False
    assert obj_members.get(s, "_life_time") == LIFETIME_UNSET
    assert (s.IsDead(), s.IsDying(), s.GetLifeTime()) == (0, 0, LIFETIME_UNSET)


def test_a_write_reaches_the_row_and_reads_back_from_it():
    s = _ship()
    obj_members.put(s, _dead=1)
    assert obj_members.get(s, "_dead") is True                       # the row's bool [ours]
    assert _h.combat_dump(_slot(s))["_dead"] == 1
    s.SetDying(1)
    assert _h.combat_dump(_slot(s))["_dying"] == 1
    s.SetLifeTime(4)
    assert type(obj_members.get(s, "_life_time")) is float and obj_members.get(s, "_life_time") == 4.0
    assert float(_h.combat_dump(_slot(s))["_life_time"]) == 4.0
    assert (s.IsDead(), s.IsDying(), s.GetLifeTime()) == (1, 1, 4.0)
    for f in _FIELDS:
        assert f not in vars(s), f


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
        obj_members.put(ship, _dead=False)
        assert tuple(_h.combat_test_can_fire(_slot(bank), now))[0] is True
    finally:
        App.g_kModelPropertyManager.ClearLocalTemplates()


def test_configure_pushes_values_written_before_it():
    """Final review (Task 4 deferred): a value written before the first
    configure() sits in the parked record (no row yet, Stage 7a D1; C
    runtime phase 2 Task 8); configure() gives the ship its row and the
    record moves into it, and the C getters and the C++ readers return it.
    `_dead` feeds fire_gates' ship_dead, `_dying` / `_life_time` the render
    feed."""
    nc._unconfigure()
    dead, dying, alive = _ship(), _ship(), _ship()
    for s in (dead, dying, alive):
        assert handle_of(s) is None
    obj_members.put(dead, _dead=True)
    dying.SetDying(1)
    dying.SetLifeTime(4.25)
    alive.SetLifeTime(_NAN)
    for s in (dead, dying, alive):
        # No row yet: the parked record holds them (objects_native.h).
        assert _h.object_members(s)["row"] is False
    nc.configure({})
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
        _assert_all(s, "configured")


def test_the_render_feed_sees_each_dying_write():
    from tests.helpers import fake_instances
    s = _ship()
    # Item D walks the render roster (Stage 11+12 Task D1): `s` is a key of
    # the session map's owner, its instance 0 a lit one.
    owner = fake_instances.make({s: 0})

    def level():
        # (lit, preview, native, now, resend): Stage 11+12 Task D2.
        levels, python = _h.render_feed_running_levels(
            {0: 0.0}, (), True, 0.0, None)
        assert python == []
        assert levels[0][0] == 0
        return levels[0][1]
    assert level() == 1.0
    s.SetDying(1)
    assert level() == 0.0
    s.SetDying(0)
    assert level() == 1.0
    s.SetLifeTime(_T)                       # at the threshold: not dying
    assert level() == 1.0
    s.SetLifeTime(math.nextafter(_T, 0.0))  # just below: dying
    assert level() == 0.0
    obj_members.put(s, _life_time=LIFETIME_UNSET)
    assert level() == 1.0
    obj_members.put(s, _dead=True)
    assert level() == 0.0
    del owner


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
                    _v = dead, dying, life
                    obj_members.put(o, _dead=_v[0])
                    obj_members.put(o, _dying=_v[1])
                    obj_members.put(o, _life_time=_v[2])
                    out.append(o)
        return out
    for o in _build(mode, monkeypatch, make):
        for f in _FIELDS:
            assert f not in vars(o)  # owned-guard: the record holds it
        assert _h.object_members(o)["row"] is (mode != "preconfigure"
                                               and mode != "rowless")
        _assert_all(o, (mode, life, type(o).__name__))


@pytest.mark.parametrize("threshold", [5.0, 5, _NAN, -math.inf, "x"])
def test_the_threshold_is_objects_global_at_call_time(threshold, monkeypatch):
    s = _ship()
    obj_members.put(s, _life_time=7.0)
    monkeypatch.setattr(objects, "DYING_THRESHOLD", threshold)
    monkeypatch.setattr(oracle, "DYING_THRESHOLD", threshold)
    _assert_same(s, "IsDying", threshold)


def test_a_deleted_threshold_is_a_name_error(monkeypatch):
    s = _ship()
    monkeypatch.delattr(objects, "DYING_THRESHOLD")
    monkeypatch.delattr(oracle, "DYING_THRESHOLD")
    got = _assert_same(s, "IsDying", "deleted")
    assert got[:2] == ("raise", NameError), got
    obj_members.put(s, _dying=True)
    assert s.IsDying() == 1


def test_every_owned_kind_with_a_stale_handle():
    """The owned-read family (Task 3's test entries) with a stale handle:
    the dict's value, else what the descriptor raises (`_off_row`; or None,
    an optional point)."""
    ShipProbe, SubProbe, _cloak = _probe_classes()
    s = ShipProbe.__new__(ShipProbe)
    native_set_handle(s, _stale_handle())
    for e in ("drift", "ang", "acceleration"):
        _same_read(s, e, "stale, empty")
    s.__dict__["_drift_velocity"] = None  # owned-guard: fixture
    s.__dict__["_acceleration"] = (4.0, 5.0, 6.0)  # owned-guard: fixture
    for e in ("drift", "acceleration"):
        _same_read(s, e, "stale, dict")
    b = SubProbe.__new__(SubProbe)
    native_set_handle(b, _stale_handle())
    for e in ("condition", "destroyed"):
        assert _same_read(b, e, "stale, empty")[:2] == \
            ("raise", AttributeError)
    b.__dict__["_condition"] = 7  # owned-guard: fixture
    b.__dict__["_destroyed"] = 0  # owned-guard: fixture
    for e in ("condition", "destroyed"):
        assert _same_read(b, e, "stale, dict")[0] == "value"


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
        _v = False, 2.0
        obj_members.put(b, _dying=_v[0])
        obj_members.put(b, _life_time=_v[1])
        return [a, b]
    objs = _build(mode, monkeypatch, make)

    def calls():
        for o in objs:
            o.IsDead(), o.IsDying(), o.GetLifeTime()
    calls()
    seen = [n for n in _python_calls(calls)
            if not n.endswith("<locals>.calls")]
    assert seen == [], seen
