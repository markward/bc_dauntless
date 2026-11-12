"""Hull piece spheres are mirrored into the C++ collision store (native App
layer, Stage 1, Task 3): once at cache time, with a part slot per piece."""
import pytest

from engine.appc import hull_bounds as hb
from engine.appc import native_combat as nc
from engine.appc.ships import ShipClass

import _dauntless_host as _h
from tests.unit.test_hull_bounds_parts import WING_PT, BODY_PT, _nif


def _handle(obj):
    return obj.__dict__["_nslot"]


def test_pieces_pushed_at_cache():
    ship = ShipClass()
    hb.cache_hull_bound_spheres(ship, [(100.0, 0.0, 0.0, 50.0)])
    (c, r, part), = ship.__dict__["_hull_bound_spheres"]
    got = _h.combat_test_coll_pieces(_handle(ship))
    assert got == [(c[0], c[1], c[2], r, -1)]


def test_no_pieces_reads_none_and_unregister_forgets():
    ship = ShipClass()
    h = _handle(ship)
    assert _h.combat_test_coll_pieces(h) is None
    hb.cache_hull_bound_spheres(ship, [(1.0, 0.0, 0.0, 2.0)])
    assert _h.combat_test_coll_pieces(h) is not None
    _h.combat_unregister(h)
    assert _h.combat_test_coll_pieces(h) is None


def test_recache_replaces_and_empty_clears():
    ship = ShipClass()
    h = _handle(ship)
    hb.cache_hull_bound_spheres(ship, [(1.0, 0.0, 0.0, 2.0), (3.0, 0.0, 0.0, 2.0)])
    assert len(_h.combat_test_coll_pieces(h)) == 2
    hb.cache_hull_bound_spheres(ship, [(1.0, 0.0, 0.0, 2.0)])
    assert len(_h.combat_test_coll_pieces(h)) == 1
    hb.cache_hull_bound_spheres(ship, [])
    assert _h.combat_test_coll_pieces(h) is None


def test_piece_slots_follow_pose_names(monkeypatch):
    ship = ShipClass()
    ship._articulation_leaf = "birdofprey"
    h = _handle(ship)
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05), (*BODY_PT, 0.05)]))
    names = nc._pose_names(ship)
    pieces = ship.__dict__["_hull_bound_spheres"]
    tagged = [p[2] for p in pieces]
    assert "left wing" in tagged and None in tagged
    want = [names.index(p) if p is not None else -1 for p in tagged]
    assert [s[4] for s in _h.combat_test_coll_pieces(h)] == want
    assert max(want) >= 0

    new_names = tuple(reversed(names)) + ("zz-extra",)
    nc._push_pose_table(ship, h, 1, names=new_names)
    want2 = [new_names.index(p) if p is not None else -1 for p in tagged]
    assert want2 != want
    assert [s[4] for s in _h.combat_test_coll_pieces(h)] == want2
