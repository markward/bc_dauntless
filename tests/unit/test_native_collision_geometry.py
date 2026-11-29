"""The native contact geometry (native App layer, Stage 1, Task 4) is
bit-exact with the per-pair Python helpers engine/appc/collisions.py keeps
(the snapshot body, the bubble, the ellipsoid, the radii), and with the
recorded answers of the deleted pair geometry (the piece narrow phase, the
hull and shield contacts; T20 slice 20-J): the frozen copies,
tests/helpers/oracle_collisions.py, were recorded as
tests/fixtures/collision_geometry_vectors.json.gz, one stream per test
(tests/helpers/answer_stream.py; C runtime phase 2 hygiene slice 2.12),
over the same seeded cases.

Each test builds real objects, then compares the native twin
(`combat_test_coll_*`) with the Python function or the recorded answer,
bitwise: floats by their bytes (so -0.0 != 0.0), NaN as NaN on both sides.
A mismatch means the C++ operand order differs from the Python; never
loosen a comparison here.
"""
from tests.helpers import ship_members
from tests.helpers import obj_ids  # noqa: E402
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import math
import random
import struct
from dataclasses import replace

import App
import pytest

import _dauntless_host as _h
from engine.appc import collision_state
from engine.appc import collisions as C
from tests.helpers import oracle_collisions as O
from tests.helpers import answer_stream as ans
from engine.appc import hull_bounds as hb
from engine.appc import native_collisions
from engine.appc import native_combat as nc
from engine.appc.debris_chunk import DebrisChunk
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.planet import Planet_Create
from engine.appc.ships import ShipClass
from engine.systems.frames import shifted
from tests.helpers.shielded_ship import make_shielded_ship
from tests.unit.test_hull_bounds_parts import BODY_PT, WING_PT, _nif, _pose
from tests.helpers import art_members

N = 500
NAN = float("nan")
ZERO = (0.0, 0.0, 0.0)


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "collision_geometry", "geometry")


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    nc.drain(boundary=True)
    yield
    App.g_kSetManager._sets.clear()
    _settle()


# ── Comparison ───────────────────────────────────────────────────────────────

def _same(a, b) -> bool:
    """Bitwise equality, recursively: floats by bytes, NaN as NaN."""
    if isinstance(a, float) or isinstance(b, float):
        if not (isinstance(a, float) and isinstance(b, float)):
            return False
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        return struct.pack("<d", a) == struct.pack("<d", b)
    if isinstance(a, (tuple, list)) or isinstance(b, (tuple, list)):
        if not (isinstance(a, (tuple, list)) and isinstance(b, (tuple, list))):
            return False
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def _p(v):
    return (v.x, v.y, v.z)


def _plain(x):
    """A Python helper's answer as plain tuples (TGPoint3 -> (x, y, z))."""
    if isinstance(x, TGPoint3):
        return _p(x)
    if isinstance(x, tuple):
        return tuple(_plain(v) for v in x)
    return x


def _body(b):
    return (_p(b.center), b.radius, b.inv_mass, b.is_movable, _p(b.velocity),
            _p(b.angular), b.shrink)


def _key(obj):
    return collision_state.key_of(obj)


K = None


def _k():
    global K
    if K is None:
        K = native_collisions.constants()
    return K


# ── Scene builders ───────────────────────────────────────────────────────────

def _r3(rng, lo, hi):
    return (rng.uniform(lo, hi), rng.uniform(lo, hi), rng.uniform(lo, hi))


def _rot(rng) -> TGMatrix3:
    axis = _r3(rng, -1.0, 1.0)
    n = math.sqrt(sum(a * a for a in axis)) or 1.0
    m = TGMatrix3()
    m.MakeRotation(rng.uniform(-math.pi, math.pi),
                   TGPoint3(axis[0] / n, axis[1] / n, axis[2] / n))
    return m


def _orient(rng, obj):
    m = _rot(rng)
    obj.AlignToVectors(m.GetCol(1), m.GetCol(2))


def _scale(rng):
    u = rng.random()
    if u < 0.05:
        return 0.0
    if u < 0.08:
        return -1.5
    if u < 0.10:
        return NAN
    return rng.uniform(0.3, 3.0)


def _spin(rng):
    u = rng.random()
    if u < 0.3:
        return None
    if u < 0.45:
        return TGPoint3(0.0, 0.0, 0.0)
    if u < 0.55:
        return TGPoint3(0.0, -0.0, rng.uniform(-1, 1))
    return TGPoint3(*_r3(rng, -1.0, 1.0))


def _maybe_overlay(rng, obj):
    u = rng.random()
    if u < 0.4:
        collision_state.set_overlay(obj, None)
    elif u < 0.5:
        collision_state.set_overlay(obj, TGPoint3(0.0, -0.0, 0.0))
    else:
        collision_state.set_overlay(obj, TGPoint3(*_r3(rng, -3.0, 3.0)))


def _ship(rng, pos=None, rock=False, immobile=False):
    nc.drain(boundary=True)   # no tick runs here to apply the frees
    if rock:
        from engine.rocks.rock import RockClass_Create
        s = RockClass_Create(1.0, name="Rock", hull=1.0e9, mass=100.0)
    else:
        s = ShipClass()
    s.SetRadius(rng.uniform(0.2, 4.0))
    s.SetScale(_scale(rng))
    s.SetTranslateXYZ(*(pos if pos is not None else _r3(rng, -20.0, 20.0)))
    _orient(rng, s)
    s.SetMass(rng.choice([0.0, -3.0, rng.uniform(1.0, 5000.0)]))
    v = _r3(rng, -10.0, 10.0)
    if rng.random() < 0.2:
        v = (-0.0, v[1], -0.0)      # -0.0 + a zero overlay is +0.0
    s.SetVelocity(TGPoint3(*v))
    spin = _spin(rng)
    # A ship's spin is owned by its row (Stage 3c) and never None (the setter
    # raises TypeError): the None draw keeps the default zero point, which
    # every reader treats as None's no spin. (A DebrisChunk keeps None.)
    if spin is not None:
        ship_members.put(s, _current_angular_velocity=spin)
    if immobile:
        if rng.random() < 0.5:
            s.SetStatic(1)
        else:
            s.SetStationary(1)
    _maybe_overlay(rng, s)
    return s


def _planet(rng, pos=None):
    nc.drain(boundary=True)   # no tick runs here to apply the frees
    p = Planet_Create(rng.uniform(1.0, 30.0), "")
    p.SetScale(_scale(rng))
    p.SetTranslateXYZ(*(pos if pos is not None else _r3(rng, -40.0, 40.0)))
    _orient(rng, p)
    _maybe_overlay(rng, p)
    return p


_ORIGIN = []


def _chunk(rng, pos=None):
    nc.drain(boundary=True)   # no tick runs here to apply the frees
    if not _ORIGIN:
        _ORIGIN.append(ShipClass())
    loc = TGPoint3(*(pos if pos is not None else _r3(rng, -20.0, 20.0)))
    c = DebrisChunk(0, _ORIGIN[0], 3, rng.uniform(0.5, 50.0),
                    rng.uniform(0.1, 2.0), rng.uniform(0.5, 2.0),
                    TGPoint3(0.0, 0.0, 0.0), loc, _rot(rng),
                    TGPoint3(*_r3(rng, -5.0, 5.0)), _spin(rng), 0x7C000001)
    _maybe_overlay(rng, c)   # its record IS its pose row (Stage 11+12 C2)
    return c


def _pieces(rng, ship, n=None):
    n = rng.randint(1, 6) if n is None else n
    hb.cache_hull_bound_spheres(
        ship, _nif([(*_r3(rng, -2.0, 2.0), rng.uniform(0.2, 1.5))
                    for _ in range(n)]))


def _settle():
    """Free this test's dead objects now and drain their mirror frees. The
    events the shielded-ship builder posts keep every ship in the id
    registry (tests/conftest.py clears it between tests), so without this
    one clear frees ~13,000 rows with no drain and trips native_combat's
    pending-frees warning. Nothing here looks objects up by id."""
    from engine.core import ids
    obj_ids.strong_clear()
    gc.collect()
    nc.drain(boundary=True)


def _offset(rng):
    return ZERO if rng.random() < 0.5 else _r3(rng, -3.0, 3.0)


def _bodies(a, b, off):
    """The deleted pair body's view (oracle_collisions): B's centre shifted
    into A's frame."""
    ba, bb = C._resolve_body(a), C._resolve_body(b)
    if off != C._NO_OFFSET:
        bb = replace(bb, center=shifted(bb.center, off))
    return ba, bb


# ── The tests ────────────────────────────────────────────────────────────────

def test_snapshot_matches_resolve_body():
    rng = random.Random(1234)
    seen = set()
    for i in range(N):
        kind = i % 5
        if kind == 0:
            obj = _ship(rng)
        elif kind == 1:
            obj = _ship(rng, immobile=True)
        elif kind == 2:
            obj = _planet(rng)
        elif kind == 3:
            obj = _chunk(rng)
        else:
            obj = _ship(rng, rock=True)
        want = _body(C._resolve_body(obj))
        got = _h.combat_test_coll_snapshot(*_key(obj), _k())
        assert _same(want, got), (i, kind, want, got)
        assert _same(C.world_radius(obj),
                     _h.combat_test_coll_world_radius(*_key(obj)))
        seen.add((kind, want[3], want[5] != ZERO))
    # Every kind, a moving spinner among the movers.
    assert {k for k, _m, _s in seen} == {0, 1, 2, 3, 4}
    assert (0, True, True) in seen and (3, True, True) in seen


def test_closest_on_ellipsoid_matches():
    rng = random.Random(1234)
    for i in range(N):
        e = _r3(rng, 0.05, 8.0)
        d = _r3(rng, -1.0, 1.0)
        f = rng.uniform(1.0 + 1e-9, 4.0)
        # Outside the ellipsoid: scale a direction past its surface.
        s = math.sqrt(sum((d[j] / e[j]) ** 2 for j in range(3))) or 1.0
        y = tuple(d[j] / s * f for j in range(3))
        want = C._closest_on_ellipsoid(e, y)
        got = _h.combat_test_coll_closest_on_ellipsoid(e, y)
        assert _same(want, got), (i, e, y, want, got)


def _piece_answer(ans):
    if ans is None:
        return None
    if ans == ():
        return ()
    ca, ra, cb, rb = ans
    return (_p(ca), ra, _p(cb), rb)


def _kind(got):
    """A narrow-phase answer's kind (none, miss, hit)."""
    return "none" if got is None else "miss" if got == () else "hit"


def _check_overlap(a, b, off, tag):
    """The C narrow phase held to the deleted Python's recorded answer;
    returns the C answer."""
    want = ans.plain(ans.want("piece overlap", lambda: _piece_answer(
        O._deepest_piece_overlap(a, b, off))))
    got = _h.combat_test_coll_piece_overlap(*_key(a), *_key(b), off, _k())
    assert _same(want, got), (tag, want, got)
    return got


def test_piece_overlap_matches():
    rng = random.Random(1234)
    outcomes = set()
    for i in range(N):
        a = _ship(rng, pos=_r3(rng, -2.0, 2.0))
        b = _ship(rng, pos=_r3(rng, -6.0, 6.0))
        if rng.random() < 0.9:
            _pieces(rng, a)
        if rng.random() < 0.9:
            _pieces(rng, b)
        got = _check_overlap(a, b, _offset(rng), i)
        outcomes.add(_kind(got))
    assert outcomes == {"none", "miss", "hit"}


def _plain_ship(pos, radius, pieces):
    s = ShipClass()
    s.SetRadius(radius)
    s.SetTranslateXYZ(*pos)
    hb.cache_hull_bound_spheres(s, _nif(pieces))
    return s


def test_piece_overlap_exact_ties_and_cull_boundary():
    """Two cases random draws never hit. A piece EXACTLY at a cull's reach
    is kept (the cull rejects only `>`); and of two equally deep pairs the
    FIRST wins (`pen > best_pen`)."""
    # A's only piece sits exactly world_radius(B) + r from B's centre.
    a = _plain_ship((0.0, 0.0, 0.0), 2.0, [(0.0, 0.0, 0.0, 1.0)])
    b = _plain_ship((3.0, 0.0, 0.0), 2.0, [(-1.5, 0.0, 0.0, 1.0)])
    got = _check_overlap(a, b, ZERO, "boundary")
    assert got and got[0] == (0.0, 0.0, 0.0)
    # Two A pieces equally deep against B's one.
    a = _plain_ship((0.0, 0.0, 0.0), 3.0,
                    [(0.0, 1.0, 0.0, 1.0), (0.0, -1.0, 0.0, 1.0)])
    b = _plain_ship((1.0, 0.0, 0.0), 3.0, [(0.0, 0.0, 0.0, 1.0)])
    got = _check_overlap(a, b, ZERO, "tie")
    assert got and got[0] == (0.0, 1.0, 0.0)


def _rigged(rng):
    ship = ShipClass()
    art_members.set_leaf(ship, "birdofprey")
    hb.cache_hull_bound_spheres(
        ship, _nif([(*WING_PT, 0.05), (*BODY_PT, 0.05)]))
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)
    _orient(rng, ship)
    return ship


def test_piece_overlap_posed_and_detached():
    from engine.appc import part_severance as ps
    rng = random.Random(1234)
    ship = _rigged(rng)
    _pose(ship, 0.7)
    nc.push_posed_parts(ship)
    h = handle_of(ship)
    assert _h.part_posed_flag(ship) == 1
    assert any(p[4] >= 0 for p in _h.combat_test_coll_pieces(h))
    wing_rest = hb.hull_spheres_world(ship)

    def _probe(tag):
        hits = 0
        for i in range(N):
            other = _ship(rng, pos=_r3(rng, -1.2, 1.2))
            _pieces(rng, other, n=rng.randint(1, 3))
            for a, b in ((ship, other), (other, ship)):
                got = _check_overlap(a, b, _offset(rng), (tag, i))
                hits += bool(got)
        return hits

    # The posed wing piece really is off its rest centre.
    from engine.appc import articulation
    (wc, _wr, wpart), = [p for p in ship.__dict__["_hull_bound_spheres"]
                          if p[2] is not None]
    assert articulation.part_transform_point(ship, wc, part=wpart) != wc
    assert _probe("posed") > 0
    assert ps.sever(ship, None, "left wing") == "left wing"
    assert len(_h.combat_test_coll_pieces(h)) == 1
    assert len(hb.hull_spheres_world(ship)) == len(wing_rest) - 1
    assert _probe("detached") > 0


def _bubble_answer(a):
    if a is None:
        return None
    if a is C._BUBBLE_MISS:
        return "miss"
    point, nw, pen = a
    return (_p(point), tuple(nw), pen)


def test_bubble_contact_matches_all_branches():
    rng = random.Random(1234)
    seen = set()
    for i in range(N + 40):
        if i % 25 == 0:
            _settle()
        half = _r3(rng, 0.3, 3.0)
        ship = make_shielded_ship(half=half)
        ship.SetScale(_scale(rng) if rng.random() < 0.3 else 1.0)
        ship.SetTranslateXYZ(*_r3(rng, -5.0, 5.0))
        _orient(rng, ship)
        if rng.random() < 0.08:
            ship_members.put(ship, _shield_hull_box=None)
        rock = _ship(rng, rock=True)
        rock.SetRadius(rng.uniform(0.1, 2.0))
        rock.SetScale(1.0)
        sp = ship.GetWorldLocation()
        if i >= N:
            # Centre just past the surface on an axis: the gradient branch.
            ship.SetScale(1.0)
            ship.AlignToVectors(TGPoint3(0.0, 1.0, 0.0), TGPoint3(0.0, 0.0, 1.0))
            e1 = half[1] * 3.0 ** 0.5
            rock.SetTranslateXYZ(sp.x, sp.y + e1 * (1.0 + 2.0 ** -50), sp.z)
        else:
            reach = max(half) * 2.2 * (ship.GetScale() if ship.GetScale() > 0 else 1.0)
            d = _r3(rng, -1.0, 1.0)
            rock.SetTranslateXYZ(sp.x + d[0] * reach, sp.y + d[1] * reach,
                                 sp.z + d[2] * reach)
        off = _offset(rng)
        sb, rb = _bodies(ship, rock, off)
        want = _bubble_answer(C._bubble_contact(sb, rb))
        got = _h.combat_test_coll_bubble_contact(*_key(ship), *_key(rock), off,
                                                 _k())
        assert _same(want, got), (i, want, got)
        seen.add("hull" if want is None else "miss" if want == "miss"
                 else "hit")
    assert seen == {"hull", "miss", "hit"}


def _hull_answer(a):
    if a is None:
        return None
    n, pen, r_small, ba, bb, reach = a
    return (tuple(n), pen, r_small, _p(ba), _p(bb), reach)


def _any_body(rng, pos):
    u = rng.random()
    if u < 0.55:
        s = _ship(rng, pos=pos, immobile=rng.random() < 0.1)
        if rng.random() < 0.7:
            _pieces(rng, s)
        return s
    if u < 0.7:
        return _ship(rng, pos=pos, rock=True)
    if u < 0.85:
        return _planet(rng, pos=pos)
    return _chunk(rng, pos=pos)


def _narrowed(ba, bb, a, b, off):
    """The kind of the C narrow phase the hull contact of (ba, bb) asks,
    or None when it returns before it (the broad phase misses, or the
    bodies are concentric): the deleted _hull_contact's own gates."""
    dx = bb.center.x - ba.center.x
    dy = bb.center.y - ba.center.y
    dz = bb.center.z - ba.center.z
    dist2 = dx * dx + dy * dy + dz * dz
    sum_r = ba.contact + bb.contact
    if dist2 >= sum_r * sum_r or math.sqrt(dist2) < 1e-9:
        return None
    return _kind(_h.combat_test_coll_piece_overlap(*_key(a), *_key(b), off,
                                                   _k()))


def test_hull_contact_matches():
    rng = random.Random(1234)
    seen = set()
    narrowed = {"none": 0, "miss": 0, "hit": 0}
    for i in range(N):
        a = _any_body(rng, _r3(rng, -2.0, 2.0))
        u = rng.random()
        if u < 0.06:
            pos = _p(a.GetWorldLocation())          # concentric
        elif u < 0.12:
            pos = (NAN, rng.uniform(-1, 1), 0.0)    # NaN centre
        else:
            pos = _r3(rng, -6.0, 6.0)
        b = _any_body(rng, pos)
        if u < 0.06 and rng.random() < 0.5 and isinstance(b, ShipClass):
            # Concentric bodies return before the narrow phase (dist <
            # 1e-9); the narrowed ndist < 1e-9 branch has its own test.
            hb.cache_hull_bound_spheres(b, _nif([(0.0, 0.0, 0.0, 1.0)]))
            if isinstance(a, ShipClass):
                hb.cache_hull_bound_spheres(a, _nif([(0.0, 0.0, 0.0, 1.0)]))
        off = _offset(rng)
        ba, bb = _bodies(a, b, off)
        want = ans.plain(ans.want("hull contact", lambda: _hull_answer(
            O._hull_contact(ba, bb, off))))
        got = _h.combat_test_coll_hull_contact(*_key(a), *_key(b), off, _k())
        assert _same(want, got), (i, want, got)
        seen.add(got is None)
        kind = _narrowed(ba, bb, a, b, off)
        if kind is not None:
            narrowed[kind] += 1
    assert seen == {True, False}
    assert all(narrowed.values()), narrowed


def test_hull_contact_coincident_piece_centres():
    """The narrowed `ndist < 1e-9` branch: the bodies overlap at a real
    distance, but their deepest pieces share one centre."""
    a = _plain_ship((0.0, 0.0, 0.0), 2.0, [(0.0, 0.0, 0.0, 1.0)])
    b = _plain_ship((0.5, 0.0, 0.0), 2.0, [(-0.5, 0.0, 0.0, 1.0)])
    over = _check_overlap(a, b, ZERO, "coincident")
    assert over and over[0] == over[2]             # coincident centres
    ba, bb = _bodies(a, b, ZERO)
    want = ans.plain(ans.want("hull contact", lambda: _hull_answer(
        O._hull_contact(ba, bb, ZERO))))
    got = _h.combat_test_coll_hull_contact(*_key(a), *_key(b), ZERO, _k())
    assert got is None
    assert _same(want, got), got


def test_all_pieces_severed_is_a_miss_not_broad_phase():
    """Every piece on a severed part: Python still has hull bounds (the
    cache keeps the pieces), so the narrow phase is a definitive miss, not a
    fall back to the bounding spheres."""
    from engine.appc import part_severance as ps
    ship = ShipClass()
    art_members.set_leaf(ship, "birdofprey")
    ship.SetRadius(2.0)
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05)]))
    (_c, _r, part), = ship.__dict__["_hull_bound_spheres"]
    assert part == "left wing"
    assert ps.sever(ship, None, part) == part
    assert hb.has_hull_bounds(ship)
    other = _plain_ship((0.5, 0.0, 0.0), 2.0, [(0.0, 0.0, 0.0, 1.0)])
    for a, b in ((ship, other), (other, ship)):
        assert _check_overlap(a, b, ZERO, "severed") == ()
        ba, bb = _bodies(a, b, ZERO)
        want = ans.plain(ans.want("hull contact", lambda: _hull_answer(
            O._hull_contact(ba, bb, ZERO))))
        got = _h.combat_test_coll_hull_contact(*_key(a), *_key(b), ZERO,
                                               _k())
        assert got is None
        assert _same(want, got), got


def _shield_answer(a):
    if a is None or isinstance(a, bool):
        return a
    if a is C._BUBBLE_MISS:
        return "miss"
    n, pen, r_small, ba, bb, reach, point, ship_is_a = a
    return (tuple(n), pen, r_small, _p(ba), _p(bb), reach, _p(point),
            ship_is_a)


def test_shield_contact_matches():
    rng = random.Random(1234)
    seen = set()
    for i in range(N):
        if i % 25 == 0:
            _settle()
        ship = make_shielded_ship(half=_r3(rng, 0.3, 3.0),
                                  shields_up=rng.random() < 0.8)
        ship.SetTranslateXYZ(*_r3(rng, -2.0, 2.0))
        _orient(rng, ship)
        if rng.random() < 0.1:
            ship_members.put(ship, _shield_hull_box=None)
        u = rng.random()
        if u < 0.7:
            other = _ship(rng, pos=_r3(rng, -6.0, 6.0), rock=True)
        elif u < 0.8:
            other = _ship(rng, pos=_r3(rng, -6.0, 6.0))
        elif u < 0.9:
            other = _planet(rng, pos=_r3(rng, -6.0, 6.0))
        else:
            other = _chunk(rng, pos=_r3(rng, -6.0, 6.0))
        a, b = (ship, other) if rng.random() < 0.5 else (other, ship)
        off = _offset(rng)
        ba, bb = _bodies(a, b, off)
        want = ans.plain(ans.want("shield contact", lambda: _shield_answer(
            O._shield_contact(ba, bb))))
        got = _h.combat_test_coll_shield_contact(*_key(a), *_key(b), off, _k(),
                                                 False, -1)
        assert _same(want, got), (i, want, got)
        seen.add("none" if got is None else "miss" if got == "miss"
                 else "flag" if isinstance(got, bool) else "hit")
    assert seen == {"none", "miss", "flag", "hit"}


def test_scuff_radius_matches():
    rng = random.Random(1234)
    for i in range(N):
        r = rng.choice([0.0, -0.5, NAN, rng.uniform(0.0, 3.0)])
        pen = rng.choice([0.0, -0.1, rng.uniform(0.0, 2.0), 1e-9])
        assert _same(C.scuff_radius_gu(r, pen),
                     _h.combat_test_coll_scuff_radius(r, pen, _k())), (r, pen)


def test_chunk_row_round_trips_and_is_forgotten():
    rng = random.Random(1234)
    c = _chunk(rng)
    key = _h.chunk_key(c)
    assert _h.combat_test_coll_chunk(key) is not None
    _h.chunks_clear(False)        # a release: the chunk table's (C2)
    assert _h.combat_test_coll_chunk(key) is None
    with pytest.raises(ValueError):
        _h.combat_test_coll_snapshot(1, key, _k())
