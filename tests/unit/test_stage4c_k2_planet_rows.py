"""Native App layer Stage 4c Task 4 (spec 2026-11-15-native-app-stage4c-
rosters-design.md section 2.4, R1, R4, R6): THE BLOCKER's planets -- the
rows K2's per-step context and the beam feed send -- are read natively
(`_dauntless_host.combat_k2_planets`) from the set index's members and the
planets' own reads, not by native_combat's Python walk.

The contract is EQUALITY with the walk it replaced, held as RECORDED
VECTORS (tests/fixtures/k2_planets_vectors.json; native App layer Stage 7d
Task 5, spec 2026-11-18-native-app-stage7d-set-membership-design.md
section 6.2, the oracle policy: freeze, record, retire). They were recorded
from the frozen walk (the retired tests/helpers/oracle_k2_planets:
``_k2_step_sets`` / ``_k2_planet_rows``) while the native read agreed with
it, before `_containing_set` became C++-owned: the step's sets
(first-seen ``_containing_set`` order, Set-rowed only) and the rows (each
set's Planets, a Sun included, in slot order with multiplicity, each only
when its containing set is that set; its handle, location, world radius,
instance entry and hidden flag), float values included (by hex), and the
overriding classes' call counts, for every state: two-set members, hidden
planets, overriding classes, a value changed this tick, row-less planets,
pre-configure. Objects appear by label (their class and name), never by
handle: handles differ run to run.

RE-RECORDED ONCE under Ruling OVR-1 (Mark's option A, 2026-11-22: native
code ignores Python overrides everywhere): the read no longer honours a
planet class's own GetRadius / GetWorldLocation / GetContainingSet /
IsHidden or an instance-assigned IsHidden. Every ObjectClass planet is read
through its C functions on its record, so the overriding classes' call
counts are all 0 and their rows carry the record's values; a Python caller
still sees the override (test_an_override_changes_python_callers_only).
Only an object that is no ObjectClass is asked by attribute.

RE-RECORDING (only for an intended, reviewed change to the read; the diff
of the fixture is the review): run this file with DAUNTLESS_RECORD_VECTORS=1
(or a path, to write there instead). The LIVE read is then recorded, not
compared, and the fixture is written once every case has run (its about
line is _ABOUT), so run the whole file and review the fixture's diff before
committing. The recording is deterministic: today it writes the committed
bytes.
"""
import json
import math
import os
import random
from pathlib import Path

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


# ── Overriding classes: the read never calls them (Ruling OVR-1) ───────────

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


_VECTORS_PATH = (Path(__file__).resolve().parents[1] / "fixtures"
                 / "k2_planets_vectors.json")
#: The fixture's about line, written by the recorder.
_ABOUT = (
    "THE BLOCKER's planet rows (combat_k2_planets). First recorded from the "
    "frozen walk tests/helpers/oracle_k2_planets (_k2_step_sets / "
    "_k2_planet_rows) while the native read agreed with it (native App "
    "layer Stage 7d Task 5; spec 2026-11-18-native-app-stage7d-set-"
    "membership-design.md section 6.2); re-recorded ONCE from the native "
    "read under Ruling OVR-1 (C runtime phase 2, Mark's option A: native "
    "code ignores Python overrides, so the overriding classes are read "
    "through their C functions and never called). Read by "
    "tests/unit/test_stage4c_k2_planet_rows.py. Never hand-edit.")
_cases = []

#: Record mode (see the module docstring): a path, or "1" for the fixture.
_RECORD_ENV = "DAUNTLESS_RECORD_VECTORS"
_RECORDED = {}


def _record_target():
    v = os.environ.get(_RECORD_ENV)
    if not v:
        return None
    return _VECTORS_PATH if v == "1" else Path(v)


def encode_vectors(about, cases) -> str:
    """The fixture's text: the about line, then one case per line, cases
    sorted, compact JSON."""
    lines = ",\n".join(
        "  %s: %s" % (json.dumps(k), json.dumps(cases[k],
                                                 separators=(",", ":")))
        for k in sorted(cases))
    return '{"about": %s,\n "cases": {\n%s\n }}\n' % (
        json.dumps(about), lines)


@pytest.fixture(scope="module", autouse=True)
def _write_recording():
    """Record mode: once every case has run, write the vectors."""
    yield
    target = _record_target()
    if target is None:
        return
    want = {"world%d/%s" % (seed, form)
            for seed in range(10) for form, _make in _PI_FORMS}
    want |= {"now/before", "now/after", "rowless/planet", "rowless/set",
             "rowless/pre_configure", "ctx/delta"}
    if set(_RECORDED) == want:
        target.write_text(encode_vectors(_ABOUT, _RECORDED), encoding="utf-8")


def _vectors() -> dict:
    """The recorded cases, read once."""
    if not _cases:
        with open(_VECTORS_PATH, encoding="utf-8") as f:
            _cases.append(json.load(f)["cases"])
    return _cases[0]


def _label(o) -> str:
    """An App object by class and name (unique in every world here)."""
    return "%s:%s" % (type(o).__name__, o.GetName())


def _v(x):
    """A scalar compared exactly, as JSON: a float by its hex (NaN equal to
    NaN), a bool, int or str with its type, None as null."""
    if x is None:
        return None
    if type(x) is float:
        return ["float", x.hex()]
    if type(x) in (bool, int, str):
        return [type(x).__name__, x]
    raise TypeError("no vector form for %r" % (x,))


class _Labeller:
    """Handles and instance values as labels: a handle by the live object
    of its row (THE ROW OBJECT TABLE), else its int; an _Iid by the planet
    keyed to it in `pi`."""

    def __init__(self, pi):
        self.iids = {}
        for p, v in (dict(pi) if pi else {}).items():
            if isinstance(v, _Iid):
                self.iids[id(v)] = "iid:" + _label(p)

    def handle(self, h):
        if type(h) is int and h >= 0:
            o = _h.combat_row_object(h)
            if o is not None:
                return ["row", _label(o)]
        return _v(h)

    def value(self, v):
        if isinstance(v, _Iid):
            return ["iid", self.iids[id(v)]]
        if isinstance(v, tuple):
            return ["tuple", [self.value(x) for x in v]]
        return _v(v)


def _labelled(sets, rows, calls, pi) -> dict:
    lab = _Labeller(pi)
    return {
        "sets": [[lab.handle(h), _label(ps)] for h, ps in sets],
        "rows": [[lab.handle(r[0]), lab.handle(r[1])]
                 + [_v(x) for x in r[2:6]] + [lab.value(r[6]), _v(r[7])]
                 for r in rows],
        "calls": list(calls),
    }


def _native(ships, pi) -> dict:
    """The native read of (ships, pi), labelled, with the overriding
    classes' call counts it made."""
    _reset_calls()
    sets, rows = _h.combat_k2_planets(ships, pi)
    return _labelled(sets, rows, _calls(), pi)


def _check(case: str, ships, pi) -> dict:
    """The native read equals the recorded vector `case` (JSON-normalised:
    tuples as lists). Returns the native value."""
    got = json.loads(json.dumps(_native(ships, pi)))
    if _record_target() is not None:
        _RECORDED[case] = got
        return got
    assert got == _vectors()[case], case
    return got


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


_PI_FORMS = (
    ("pi", lambda pi: pi),
    # A plain empty map, None, a TrackedInstances and a map with its own get
    # read the same way.
    ("empty", lambda pi: {}),
    ("none", lambda pi: None),
    ("tracked", lambda pi: TrackedInstances(pi)),
    ("own_get", lambda pi: _OwnGet(pi)),
)


@pytest.mark.parametrize("seed", range(10))
def test_rows_equal_the_recorded_walk(seed):
    """The frozen walk as recorded (the name is kept: the gate's generated
    tier lists name it)."""
    ships, pi, planets = _world(seed)
    for form, make in _PI_FORMS:
        _check("world%d/%s" % (seed, form), ships, make(pi))


def test_the_worlds_reach_every_case():
    """The seeded worlds are not vacuous: across them, every planet kind is
    rowed, some planet is skipped for its containing set, some is hidden
    and some visible and aliases give two rows; and no override is called
    (Ruling OVR-1: native code calls the C functions)."""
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
            if any(nc._h.handle_of(p) == r[1] for r in rows):
                seen_kinds.add(type(p))
            elif frames.containing_set(p) is not None:
                skipped += 1
    assert seen_kinds == {Planet, Sun, _OwnLocation, _OwnHidden, _OwnRadius,
                          _OwnSet}
    assert hidden and visible and skipped and dup
    assert calls == 0


def test_a_value_changed_this_tick_is_read_now():
    s = _set("Now")
    ship = ShipClass_Create("Shooter")
    s.AddObjectToSet(ship, "Shooter")
    p = Planet()
    p.SetTranslateXYZ(1.0, 2.0, 3.0)
    p.SetRadius(10.0)
    s.AddObjectToSet(p, "Rock")
    _check("now/before", [ship], {})
    p.SetTranslateXYZ(4.0, 5.0, 6.0)
    p.SetScale(2.0)
    p.SetHidden(1)
    _check("now/after", [ship], {})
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
    _check("rowless/planet", [ship], {p: _Iid()})
    assert [r[1] for r in _h.combat_k2_planets([ship], {})[1]][0] == -1
    # A step set with no Set row: left out, its planets with it.
    t = _set("NoRow")
    other = ShipClass_Create("Other")
    t.AddObjectToSet(other, "Other")
    t.AddObjectToSet(Planet(), "Unseen")
    forget_row(t)
    assert nc._h.handle_of(t) is None
    got = _check("rowless/set", [other, ship], {})
    assert len(got["sets"]) == 1
    # Pre-configure: no rows at all, so no set is a step set.
    nc._unconfigure()
    _check("rowless/pre_configure", [ship], {})


def test_a_raising_override_is_never_called():
    """Ruling OVR-1: an override that raises is not called by the native
    read (it reads the record: not hidden); a Python caller still sees it
    raise. (Before: the read called it and the raise propagated.)"""
    s = _set("Boom")
    ship = ShipClass_Create("Shooter")
    s.AddObjectToSet(ship, "Shooter")

    class _Boom(Planet):
        def IsHidden(self):
            raise ZeroDivisionError("hidden")

    boom = _Boom()
    s.AddObjectToSet(boom, "Boom")
    rows = _h.combat_k2_planets([ship], {})[1]
    assert [(r[1], r[7]) for r in rows] == [(nc._h.handle_of(boom), False)]
    with pytest.raises(ZeroDivisionError):
        boom.IsHidden()


def test_an_override_changes_python_callers_only():
    """Ruling OVR-1 (Mark's option A): every ObjectClass planet is read
    through its C functions on its record. A class's own GetWorldLocation /
    IsHidden / GetRadius / GetContainingSet and an instance-assigned
    IsHidden are never called (every count 0) and never change a row; a
    Python caller still sees each of them."""
    s = _set("Own")
    ship = ShipClass_Create("Shooter")
    s.AddObjectToSet(ship, "Shooter")
    loc = _OwnLocation()
    loc.SetTranslateXYZ(7.0, 8.0, 9.0)
    loc._k = 4
    hid = _OwnHidden()
    hid._says = 1
    rad = _OwnRadius()
    rad.SetRadius(10.0)
    rad._own = 5.5
    claims = _OwnSet()
    claims._claims = None
    inst = Planet()
    inst.SetHidden(1)
    inst.IsHidden = lambda: 0
    planets = (loc, hid, rad, claims, inst)
    for i, p in enumerate(planets):
        s.AddObjectToSet(p, "O%d" % i)
    _reset_calls()
    rows = _h.combat_k2_planets([ship], {})[1]
    assert _calls() == (0, 0, 0, 0)
    by = {r[1]: r for r in rows}
    assert set(by) == {nc._h.handle_of(p) for p in planets}
    assert by[nc._h.handle_of(loc)][2:5] == (7.0, 8.0, 9.0)
    assert by[nc._h.handle_of(hid)][7] is False
    assert by[nc._h.handle_of(rad)][5] == 10.0
    assert by[nc._h.handle_of(inst)][7] is True
    # Python callers still see every override.
    assert loc.GetWorldLocation().z == 4.0
    assert hid.IsHidden() == 1
    assert rad.GetRadius() == 5.5
    assert claims.GetContainingSet() is None
    assert inst.IsHidden() == 0
    assert _calls() == (1, 1, 1, 1)


def test_the_fixture_carries_the_recorders_about_line():
    with open(_VECTORS_PATH, encoding="utf-8") as f:
        assert json.load(f)["about"] == _ABOUT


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
    want = _check("ctx/delta", [ship], {})["rows"]

    def _no(_obj):
        raise AssertionError("the Python planet walk ran")

    monkeypatch.setattr(frames, "containing_set", _no)
    # The context the C driver builds (kernel_drivers.h, THE K2 STEP step
    # 9), read through its TEST-ONLY getter: no key staged or committed.
    d = _h.test_k2_context([ship], None, {})
    got = _labelled([], d["planets"], (), {})["rows"]
    assert json.loads(json.dumps(got)) == want
    assert set(d["view_offsets"]) == {nc.REF_NONE, nc._h.handle_of(s)}


def test_the_writer_reproduces_the_committed_bytes():
    """The recorder's encoding is the fixture's, byte for byte."""
    with open(_VECTORS_PATH, encoding="utf-8", newline="") as f:
        raw = f.read()
    d = json.loads(raw)
    assert encode_vectors(d["about"], d["cases"]) == raw


def test_every_vector_is_checked():
    """The recorded cases are exactly the ones these tests check."""
    want = {"world%d/%s" % (seed, form)
            for seed in range(10) for form, _make in _PI_FORMS}
    want |= {"now/before", "now/after", "rowless/planet", "rowless/set",
             "rowless/pre_configure", "ctx/delta"}
    assert set(_vectors()) == want
