"""Native App layer Stage 4c Task 4 (spec 2026-11-15-native-app-stage4c-
rosters-design.md section 2.4, R1, R4, R6): THE BLOCKER's planets -- the
rows K2's per-step context and the beam feed send -- are read natively
(`_dauntless_host.combat_k2_planets`) from the set index's members and the
planets' own reads, not by native_combat's Python walk.

The contract is EQUALITY with the frozen walk
(tests/helpers/oracle_k2_planets: ``_k2_step_sets`` / ``_k2_planet_rows``):
the step's sets (first-seen ``_containing_set`` order, Set-rowed only) and
the rows (each set's Planets, a Sun included, in slot order with
multiplicity, each only when its containing set is that set; its handle,
location, world radius, instance entry and hidden flag), float values
included, for every state: two-set members, hidden planets, overriding
classes (their methods called exactly as often), a value changed this
tick, row-less planets, pre-configure.
"""
import math
import random

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.planet import Planet, Sun  # noqa: E402
from engine.appc.sets import SetClass  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from engine.core.tracked_instances import TrackedInstances  # noqa: E402
from engine.systems import frames  # noqa: E402
from tests.helpers import oracle_k2_planets as oracle  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    yield
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


# ── Overriding classes: the read must call them as the walk does ────────────

class _Calls:
    n = 0


class _OwnLocation(Planet):
    calls = _Calls()

    def GetWorldLocation(self):
        type(self).calls.n += 1
        return TGPoint3(1.5, -2.25, float(self.__dict__.get("_k", 3)))


class _OwnHidden(Planet):
    calls = _Calls()

    def IsHidden(self):
        type(self).calls.n += 1
        return self.__dict__.get("_says", 0)


class _OwnRadius(Sun):
    calls = _Calls()

    def GetRadius(self):
        type(self).calls.n += 1
        return self.__dict__.get("_own", 7)   # an int: float() of it


class _OwnSet(Planet):
    calls = _Calls()

    def GetContainingSet(self):
        type(self).calls.n += 1
        return self.__dict__.get("_claims")


_COUNTED = (_OwnLocation, _OwnHidden, _OwnRadius, _OwnSet)


def _reset_calls():
    for c in _COUNTED:
        c.calls.n = 0


def _calls():
    return tuple(c.calls.n for c in _COUNTED)


def _set(name):
    s = SetClass()
    s.SetName(name)
    App.g_kSetManager._sets[name] = s
    return s


def _norm(v):
    """A row value compared exactly: a float by its hex (and NaN equal to
    NaN), anything else by type and value."""
    if type(v) is float:
        return ("f", v.hex())
    if isinstance(v, (tuple, list)):
        return tuple(_norm(x) for x in v)
    return (type(v).__name__, v)


def _both(ships, pi):
    """(native, oracle): each (sets, rows) normalised, and the overriding
    classes' call counts each made."""
    _reset_calls()
    sets, rows = _h.combat_k2_planets(ships, pi)
    native = (_norm(sets), _norm(rows), _calls())
    _reset_calls()
    osets = oracle._k2_step_sets(ships)
    orows = oracle._k2_planet_rows(ships, pi, osets)
    want = (_norm(osets), _norm(orows), _calls())
    return native, want


class _Iid:
    """A stand-in planet_instances value (any object: the kernel's parse
    decides what it is)."""


class _OwnGet(dict):
    """A mapping whose own get answers: the read calls it, as `pi.get(obj)`
    does."""

    def get(self, key, default=None):
        return ("own", dict.get(self, key, default))


def _world(seed):
    """A seeded world: sets (one in no manager), ships across them, and
    planets of every kind and state; returns (ships, planet_instances,
    planets)."""
    rng = random.Random(seed)
    sets = [_set("S%d_%d" % (seed, i)) for i in range(4)]
    # A set no manager holds.
    loose = SetClass()
    loose.SetName("Loose%d" % seed)
    sets.append(loose)
    planets = []
    kinds = (Planet, Sun, _OwnLocation, _OwnHidden, _OwnRadius, _OwnSet)
    for i in range(18):
        cls = rng.choice(kinds)
        p = cls()
        p.SetTranslateXYZ(rng.uniform(-500, 500), rng.uniform(-500, 500),
                          rng.uniform(-500, 500))
        p.SetRadius(rng.choice((10.0, 0.0, 3, 1e-200, 250.5)))
        p.SetScale(rng.choice((1.0, 2.5, 0.0, -1.0, float("nan"),
                               float("inf"), 1e-200)))
        if rng.random() < 0.4:
            p.SetHidden(1)
        if cls is _OwnHidden:
            p._says = rng.choice((0, 1, 2, "", "x", None))
        if cls is _OwnRadius and rng.random() < 0.5:
            p._own = rng.choice((0, 5.5, -1))
        if cls is _OwnLocation:
            p._k = rng.choice((0, 4, -9))
        home = rng.choice(sets)
        home.AddObjectToSet(p, "P%d" % i)
        if rng.random() < 0.25:     # an alias in the same set
            home.AddObjectToSet(p, "P%d alias" % i)
        if rng.random() < 0.2:      # also in another set: contained in the last
            rng.choice(sets).AddObjectToSet(p, "P%d away" % i)
        if cls is _OwnSet:
            p._claims = rng.choice((home, None, sets[0]))
        if rng.random() < 0.2:      # an instance-assigned IsHidden
            p.IsHidden = (lambda v=rng.choice((0, 1)): v)
        planets.append(p)
    ships = []
    for i in range(10):
        s = ShipClass_Create("Ship%d_%d" % (seed, i))
        s.SetTranslateXYZ(0.0, float(i), 0.0)
        s.SetRadius(5.0)
        rng.choice(sets).AddObjectToSet(s, s.GetName())
        ships.append(s)
    lone = ShipClass_Create("Lone%d" % seed)   # in no set
    ships.append(lone)
    rng.shuffle(ships)
    ships.append(ships[0])                      # listed twice
    pi = {}
    for p in planets:
        r = rng.random()
        if r < 0.4:
            pi[p] = _Iid()
        elif r < 0.5:
            pi[p] = None
    return ships, pi, planets


@pytest.mark.parametrize("seed", range(10))
def test_rows_equal_the_frozen_walk(seed):
    ships, pi, planets = _world(seed)
    native, want = _both(ships, pi)
    assert native == want
    # A plain empty map, None, a TrackedInstances and a map with its own get
    # read the same way.
    for other in ({}, None, TrackedInstances(pi), _OwnGet(pi)):
        native, want = _both(ships, other)
        assert native == want


def test_the_worlds_reach_every_case():
    """The seeded worlds are not vacuous: across them, every planet kind is
    rowed, some planet is skipped for its containing set, some is hidden
    and some visible, aliases give two rows and an override is called."""
    seen_kinds, hidden, visible, skipped, dup, calls = set(), 0, 0, 0, 0, 0
    for seed in range(10):
        ships, pi, planets = _world(seed)
        _reset_calls()
        sets, rows = _h.combat_k2_planets(ships, pi)
        calls += sum(_calls())
        handles = [r[1] for r in rows]
        dup += len(handles) - len(set(handles))
        hidden += sum(1 for r in rows if r[7])
        visible += sum(1 for r in rows if not r[7])
        for p in planets:
            if any(nc._slot_of(p) == r[1] for r in rows):
                seen_kinds.add(type(p))
            elif frames.containing_set(p) is not None:
                skipped += 1
    assert seen_kinds == {Planet, Sun, _OwnLocation, _OwnHidden, _OwnRadius,
                          _OwnSet}
    assert hidden and visible and skipped and dup and calls


def test_a_value_changed_this_tick_is_read_now():
    s = _set("Now")
    ship = ShipClass_Create("Shooter")
    s.AddObjectToSet(ship, "Shooter")
    p = Planet()
    p.SetTranslateXYZ(1.0, 2.0, 3.0)
    p.SetRadius(10.0)
    s.AddObjectToSet(p, "Rock")
    native, want = _both([ship], {})
    assert native == want
    p.SetTranslateXYZ(4.0, 5.0, 6.0)
    p.SetScale(2.0)
    p.SetHidden(1)
    native, want = _both([ship], {})
    assert native == want
    row = _h.combat_k2_planets([ship], {})[1][0]
    assert row[2:6] == (4.0, 5.0, 6.0, 20.0) and row[7] is True


def test_rowless_planets_and_pre_configure():
    s = _set("Rowless")
    ship = ShipClass_Create("Shooter")
    s.AddObjectToSet(ship, "Shooter")
    p, q = Planet(), Sun()
    for i, o in enumerate((p, q)):
        o.SetTranslateXYZ(float(i), 0.0, 0.0)
        o.SetRadius(3.0)
        s.AddObjectToSet(o, "B%d" % i)
    forget_row(p)
    native, want = _both([ship], {p: _Iid()})
    assert native == want
    assert [r[1] for r in _h.combat_k2_planets([ship], {})[1]][0] == -1
    # A step set with no Set row: left out, its planets with it.
    t = _set("NoRow")
    other = ShipClass_Create("Other")
    t.AddObjectToSet(other, "Other")
    t.AddObjectToSet(Planet(), "Unseen")
    forget_row(t)
    assert nc._slot_of(t) is None
    native, want = _both([other, ship], {})
    assert native == want and len(native[0]) == 1
    # Pre-configure: no rows at all, so no set is a step set.
    nc._unconfigure()
    native, want = _both([ship], {})
    assert native == want


def test_a_raising_read_propagates():
    s = _set("Boom")
    ship = ShipClass_Create("Shooter")
    s.AddObjectToSet(ship, "Shooter")

    class _Boom(Planet):
        def IsHidden(self):
            raise ZeroDivisionError("hidden")

    s.AddObjectToSet(_Boom(), "Boom")
    with pytest.raises(ZeroDivisionError):
        _h.combat_k2_planets([ship], {})


def test_the_engine_has_no_python_planet_walk(monkeypatch):
    """The K2 context and the beam feed read the planets natively: no
    Python walk is left in the engine, and a patch of the walk's Python
    helper (frames.containing_set) is not followed (the Appc contract)."""
    assert not hasattr(nc, "_k2_planet_rows")
    assert not hasattr(nc, "_k2_step_sets")
    s = _set("Ctx")
    ship = ShipClass_Create("Shooter")
    s.AddObjectToSet(ship, "Shooter")
    p = Planet()
    p.SetRadius(4.0)
    s.AddObjectToSet(p, "Rock")
    want = oracle._k2_planet_rows([ship], {})

    def _no(_obj):
        raise AssertionError("the Python planet walk ran")

    monkeypatch.setattr(frames, "containing_set", _no)
    d = nc._K2PhaserContext(None, [ship], {}).delta()
    assert d["planets"] == want
    assert set(d["view_offsets"]) == {nc.REF_NONE, nc._slot_of(s)}
