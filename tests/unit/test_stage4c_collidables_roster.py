"""Native App layer Stage 4c Task 3 (spec 2026-11-15-native-app-stage4c-
rosters-design.md section 2.3, R1, R3, R6): the native collision stage takes
its members from the SetIndex ``collidables`` roster, not the Python
``iter_collidables`` walk (now tests/helpers/collision_diff).

The contract is ORDER EQUALITY with the frozen walk
(tests/helpers/collision_diff.iter_collidables, kept from the oracle Stage
11+12 Task C4 retired): the (kind, key) list the
step is handed -- members in ``_sets`` order, each set in slot order with
multiplicity, the ``GetRadius() > 0.0`` filter read per member at scan time
(GetRadius's own rule), row-less members refused and counted, then the
debris-chunk tail in the chunks' live order (``debris_chunk.live()``) -- is the one the walk
gives. Pair order, and so ET_OBJECT_COLLISION / ET_PLANET_COLLISION order,
follows from it (the collision vectors, tests/unit/
test_collision_vectors.py (R2), check the events themselves).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import math
import random

import pytest

import App
from tests.helpers import collision_twins
from engine.rocks.rock import is_rock

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import collision_state, collisions, debris_chunk  # noqa: E402
from engine.appc import native_collisions  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.debris_chunk import DebrisChunk  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.appc.sets import SetClass  # noqa: E402
from engine.appc.ships import ShipClass, ShipClass_Create  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from tests.helpers import collision_diff  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402

DT = 1.0 / 60.0


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    debris_chunk.clear(False)
    nc.reset()
    native_collisions.reset_counts()
    nc.configure({})
    yield
    debris_chunk.clear(False)
    App.g_kSetManager._sets.clear()
    nc.reset()
    native_collisions.reset_counts()
    _set_current_game(None)


class _OwnRadius(ShipClass):
    """An engine-style subclass with its own GetRadius: the stage never
    calls it (C runtime phase 2 Task 8, programme spec §3.2): it reads the
    native record's radius, as ObjectClass.GetRadius does."""
    calls = 0

    def GetRadius(self):
        type(self).calls += 1
        return self.__dict__.get("_own", 0.0)


class _ShadowedRadius(ShipClass):
    """A subclass whose MRO puts a property under ``_radius`` (Torpedo's
    shape): neither GetRadius nor the stage reads it (the radius is the
    native record's since C runtime phase 2 Task 8)."""

    @property
    def _radius(self):
        return self.__dict__.get("_shadow", 0.0)

    @_radius.setter
    def _radius(self, v):
        self.__dict__["_shadow_written"] = v


class _Recorder:
    """``nc._h`` with ``combat_coll_begin`` recorded: the (kind, key) roster
    the step is handed, i.e. what ``combat_coll_roster`` holds for it
    (native App layer Stage 11+12 Task C1: begin reads the held roster, no
    Python list)."""

    def __init__(self, real):
        self._real = real
        self.begun = []

    def __getattr__(self, name):
        return getattr(self._real, name)

    def combat_coll_begin(self, *args):
        self.begun.append(
            [tuple(e) for e in self._real.combat_coll_roster_held()])
        return self._real.combat_coll_begin(*args)


def _record(monkeypatch):
    rec = _Recorder(nc._h)
    monkeypatch.setattr(nc, "_h", rec)
    return rec


def _set(name):
    s = SetClass()
    s.SetName(name)
    App.g_kSetManager._sets[name] = s
    return s


def _place(obj, pos):
    obj.SetTranslateXYZ(*pos)
    return obj


def _chunk(parent, pos, label):
    m = TGMatrix3()
    c = DebrisChunk(0, parent, 3, 40.0, 0.8, 1.0, TGPoint3(0.0, 0.0, 0.0),
                    TGPoint3(*pos), m, TGPoint3(0.0, 0.0, 0.0),
                    TGPoint3(0.0, 0.0, 0.0), 0x7C200000 + label)
    collision_twins.set_overlay(c, None)   # constructed: live (C2)
    return c


def _expected(members):
    """The (kind, key) list the Python driver built from the frozen walk's
    `members`, and its no-row refusal count (the driver's own rules)."""
    out, refused = [], 0
    for o in members:
        ck = _h.chunk_key(o)
        if ck is not None:
            out.append((1, ck))
            continue
        slot = handle_of(o)
        if slot is None:
            refused += 1
            continue
        out.append((0, slot))
    return out, refused


# GetRadius's inputs the radius filter must read exactly (`r * s` for a
# positive finite scale, else `r`; then `> 0.0`).
_RADII = (2.0, 0.0, -1.0, 1e-200, 3, 0.5)
_SCALES = (1.0, 0.0, -2.0, float("nan"), float("inf"), 1e-200, 2.5, -0.0)


def _scene(seed):
    """A seeded world far apart (no pair touches): ships, rocks, planets,
    suns, an own-GetRadius ship and a shadowed-_radius ship, with assorted
    radius / scale values, aliases, a member in two sets, non-collidable
    members, a shuffled `_sets` order, and debris chunks."""
    from engine.appc.placement import Waypoint
    from engine.appc.planet import Planet_Create, Sun_Create
    from engine.appc.projectiles import Torpedo
    from engine.rocks.rock import RockClass_Create
    rng = random.Random(seed)
    sets = [_set("S%d_%d" % (seed, i)) for i in range(3)]
    made = []
    for n in range(24):
        what = rng.choice(("ship", "ship", "rock", "planet", "sun", "own",
                           "shadow", "torpedo", "waypoint", "stub"))
        name = "%s%d" % (what, n)
        if what in ("ship", "own", "shadow"):
            obj = ShipClass_Create(name)
            if what == "own":
                obj.__class__ = _OwnRadius
                obj.__dict__["_own"] = rng.choice((0.0, 1.5, -1.0, 4))
            elif what == "shadow":
                obj.__class__ = _ShadowedRadius
                obj.__dict__["_shadow"] = rng.choice((0.0, 2.0, -3.0))
        elif what == "rock":
            obj = RockClass_Create(1.0, name=name)
        elif what == "planet":
            obj = Planet_Create(10.0, "")
        elif what == "sun":
            obj = Sun_Create(10.0, 10.0, 5.0)
        elif what == "torpedo":
            obj = Torpedo()
        elif what == "waypoint":
            obj = Waypoint()
        else:
            obj = App._NamedStub(name)
        if what in ("ship", "rock", "planet", "sun", "own", "shadow"):
            obj.SetRadius(rng.choice(_RADII))
            obj.SetScale(rng.choice(_SCALES))
        if not isinstance(obj, App._NamedStub):
            _place(obj, (1000.0 * n, 0.0, 0.0))
        s = rng.choice(sets)
        s.AddObjectToSet(obj, name)
        if rng.random() < 0.2:
            s.AddObjectToSet(obj, name + "_alias")
        if rng.random() < 0.15:
            rng.choice(sets).AddObjectToSet(obj, name + "_other")
        made.append(obj)
    # A shuffled _sets order (a re-insert moves a set last).
    sets_dict = App.g_kSetManager._sets
    for s in rng.sample(sets, len(sets)):
        name = s.GetName()
        sets_dict[name] = sets_dict.pop(name)
    parent = next(o for o in made if isinstance(o, ShipClass))
    for k in range(rng.randrange(0, 4)):
        _chunk(parent, (5000.0 + 100.0 * k, 0.0, 0.0), k)
    return made


def test_the_tick_begins_from_the_roster_members(monkeypatch):
    """The tick's begin record is the roster's members (the Python walk is
    gone from the engine; it lives on as the frozen test oracle)."""
    s = _set("S")
    for i in range(3):
        ship = ShipClass_Create("Ship%d" % i)
        ship.SetRadius(2.0)
        _place(ship, (100.0 * i, 0.0, 0.0))
        s.AddObjectToSet(ship, "Ship%d" % i)

    rec = _record(monkeypatch)
    native_collisions.tick(DT)
    assert len(rec.begun) == 1 and len(rec.begun[0]) == 3
    assert native_collisions.counts()["native_frames"] == 1


@pytest.mark.parametrize("seed", range(8))
def test_the_step_is_handed_the_frozen_walks_order(monkeypatch, seed):
    """Per seed: the (kind, key) list handed to combat_coll_begin is the
    frozen walk's, member for member, the radius filter and the chunk tail
    included; the own-GetRadius ships were never asked (Task 8)."""
    _scene(seed)
    _OwnRadius.calls = 0
    members = list(collision_diff.iter_collidables())
    own_asks = _OwnRadius.calls
    rec = _record(monkeypatch)
    _OwnRadius.calls = 0
    native_collisions.tick(DT)
    want, refused = _expected(members)
    assert rec.begun == [want]
    assert native_collisions.refusals() == {"no_row": refused}
    # The overriding GetRadius is asked by neither (Task 8).
    assert _OwnRadius.calls == own_asks == 0


def test_the_scenes_reach_every_case():
    """The seeded scenes are not vacuous: across them the filter both
    admits and drops members of each sort, aliases and chunks occur."""
    kinds = set()
    for seed in range(8):
        App.g_kSetManager._sets.clear()
        debris_chunk.clear(False)
        made = _scene(seed)
        listed = [o for s in App.g_kSetManager._sets.values()
                  for o in s._objects.values()]
        members = list(collision_diff.iter_collidables())
        for o in made:
            if isinstance(o, App._NamedStub):
                continue
            tag = "rock" if is_rock(o) else type(o).__name__
            if any(m is o for m in members):
                kinds.add((tag, "in"))
            elif any(m is o for m in listed):
                kinds.add((tag, "out"))
        if any(listed.count(o) > 1 for o in listed):
            kinds.add(("alias", "in"))
        if debris_chunk.live():
            kinds.add(("chunk", "in"))
    for need in (("ShipClass", "in"), ("ShipClass", "out"),
                 ("rock", "in"), ("rock", "out"),
                 ("Planet", "in"), ("Planet", "out"),
                 ("Sun", "in"), ("Sun", "out"),
                 ("_OwnRadius", "in"), ("_OwnRadius", "out"),
                 ("_ShadowedRadius", "in"), ("_ShadowedRadius", "out"),
                 ("Torpedo", "out"), ("alias", "in"), ("chunk", "in")):
        assert need in kinds, need


def test_review_focus_4_a_radius_dropping_to_zero_leaves_the_same_frame(
        monkeypatch):
    """A ship and a planet whose radius drops to 0 (SetRadius, or a scale
    giving r * s == 0) are out of that very frame's members; restored, they
    are back the next."""
    from engine.appc.planet import Planet_Create
    s = _set("S")
    ship = ShipClass_Create("Ship")
    ship.SetRadius(2.0)
    s.AddObjectToSet(_place(ship, (0.0, 0.0, 0.0)), "Ship")
    planet = Planet_Create(10.0, "")
    s.AddObjectToSet(_place(planet, (500.0, 0.0, 0.0)), "Planet")
    other = ShipClass_Create("Other")
    other.SetRadius(2.0)
    s.AddObjectToSet(_place(other, (-500.0, 0.0, 0.0)), "Other")
    rec = _record(monkeypatch)
    slot = {id(o): handle_of(o) for o in (ship, planet, other)}
    native_collisions.tick(DT)
    ship.SetRadius(0.0)
    planet.SetScale(1e-200)
    planet.SetRadius(1e-200)            # r * s underflows to 0.0
    native_collisions.tick(DT)
    ship.SetRadius(2.0)
    planet.SetRadius(10.0)
    planet.SetScale(1.0)
    native_collisions.tick(DT)
    assert rec.begun == [
        [(0, slot[id(ship)]), (0, slot[id(planet)]), (0, slot[id(other)])],
        [(0, slot[id(other)])],
        [(0, slot[id(ship)]), (0, slot[id(planet)]), (0, slot[id(other)])],
    ]


def test_a_zeroed_ship_stops_colliding_that_frame():
    """Two overlapping ships collide; zero one's radius and the next frame
    has no contact."""
    s = _set("S")
    a = ShipClass_Create("A")
    b = ShipClass_Create("B")
    for o, x in ((a, 0.0), (b, 1.0)):
        o.SetRadius(2.0)
        o.SetMass(1000.0)
        s.AddObjectToSet(_place(o, (x, 0.0, 0.0)), o.GetName())
    b.SetRadius(0.0)
    assert native_collisions.tick(DT) == []
    assert native_collisions.counts()["impacts"] == 0


def test_a_rowless_member_is_refused_after_the_radius_filter():
    """A row-less member (forget_row, 3e Task 6) is refused and counted as
    before; a row-less one with radius 0 is filtered first, never counted
    (the walk filters before the driver refuses)."""
    s = _set("S")
    gone = ShipClass_Create("Gone")
    gone.SetRadius(2.0)
    s.AddObjectToSet(_place(gone, (0.0, 0.0, 0.0)), "Gone")
    flat = ShipClass_Create("Flat")
    flat.SetRadius(0.0)
    s.AddObjectToSet(_place(flat, (100.0, 0.0, 0.0)), "Flat")
    kept = ShipClass_Create("Kept")
    kept.SetRadius(2.0)
    s.AddObjectToSet(_place(kept, (200.0, 0.0, 0.0)), "Kept")
    forget_row(gone, flat)
    native_collisions.tick(DT)
    assert native_collisions.refusals() == {"no_row": 1}
    assert native_collisions.counts()["native_frames"] == 1


def test_a_raising_get_radius_override_is_never_called(monkeypatch):
    """A GetRadius override (here one that raises) changes Python callers
    only: the stage reads the native record's radius and begins with both
    members (C runtime phase 2 Task 8, programme spec §3.2)."""
    s = _set("S")
    ok = ShipClass_Create("Ok")
    ok.SetRadius(2.0)
    s.AddObjectToSet(_place(ok, (0.0, 0.0, 0.0)), "Ok")

    class _Boom(ShipClass):
        def GetRadius(self):
            raise ZeroDivisionError("boom")
    bad = ShipClass_Create("Bad")
    bad.__class__ = _Boom
    bad.SetRadius(2.0)
    s.AddObjectToSet(_place(bad, (100.0, 0.0, 0.0)), "Bad")
    rec = _record(monkeypatch)
    native_collisions.tick(DT)
    assert len(rec.begun) == 1 and len(rec.begun[0]) == 2


def test_a_nan_radius_is_filtered_as_python_filters_it(monkeypatch):
    """`nan > 0.0` is False: a NaN radius is out; an infinite scale is not
    applied (r alone)."""
    s = _set("S")
    a = ShipClass_Create("A")
    a.SetRadius(float("nan"))
    s.AddObjectToSet(_place(a, (0.0, 0.0, 0.0)), "A")
    b = ShipClass_Create("B")
    b.SetRadius(2.0)
    b.SetScale(float("inf"))
    s.AddObjectToSet(_place(b, (100.0, 0.0, 0.0)), "B")
    assert list(collision_diff.iter_collidables()) == [b]
    rec = _record(monkeypatch)
    native_collisions.tick(DT)
    assert rec.begun == [[(0, handle_of(b))]]
