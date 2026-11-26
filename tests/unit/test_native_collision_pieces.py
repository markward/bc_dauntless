"""Hull piece spheres are mirrored into the C++ collision store (native App
layer, Stage 1, Task 3): once at cache time, with a part slot per piece."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

from engine.appc import hull_bounds as hb
from engine.appc import native_combat as nc
from engine.appc.ships import ShipClass

import _dauntless_host as _h
from tests.unit.test_hull_bounds_parts import WING_PT, BODY_PT, _nif, _pose
from tests.helpers.rowless import forget_row
from tests.helpers import art_members


def _handle(obj):
    return handle_of(obj)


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
    art_members.set_leaf(ship, "birdofprey")
    h = _handle(ship)
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05), (*BODY_PT, 0.05)]))
    _pose(ship, 1.0)
    names = nc._pose_names(ship)
    nc._push_pose_table(ship, h, 1, names=names)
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


def _rigged():
    ship = ShipClass()
    art_members.set_leaf(ship, "birdofprey")
    h = _handle(ship)
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05), (*BODY_PT, 0.05)]))
    return ship, h


def test_severed_part_pieces_not_pushed():
    from engine.appc import part_severance as ps
    ship, h = _rigged()
    assert len(_h.combat_test_coll_pieces(h)) == 2
    assert ps.sever(ship, None, "left wing") == "left wing"
    left = _h.combat_test_coll_pieces(h)
    assert len(left) == 1
    body, = [p for p in ship.__dict__["_hull_bound_spheres"] if p[2] is None]
    assert left[0][3] == body[1]


def test_slots_minus_one_while_pose_table_empty():
    ship, h = _rigged()
    assert nc._posed_flag(ship) == 0
    assert all(p[4] == -1 for p in _h.combat_test_coll_pieces(h))


def test_pose_value_change_does_not_repush(monkeypatch):
    ship, h = _rigged()
    names = nc._pose_names(ship)
    nc._push_pose_table(ship, h, 1, names=names)
    assert any(p[4] >= 0 for p in _h.combat_test_coll_pieces(h))
    calls = []
    real = _h.combat_coll_set_pieces
    monkeypatch.setattr(_h, "combat_coll_set_pieces",
                        lambda *a: (calls.append(a), real(*a))[1])
    nc._push_pose_table(ship, h, 1, names=names)
    nc._push_pose_table(ship, h, 1, names=names)
    assert calls == []
    nc._push_pose_table(ship, h, 1, names=names + ("zz",))
    assert len(calls) == 1


def test_pieces_cleared_at_mission_reset():
    ship, h = _rigged()
    assert _h.combat_test_coll_pieces(h) is not None
    _h.combat_clear()
    assert _h.combat_test_coll_pieces(h) is None


def test_dropped_row_forgets_pieces_state():
    """forget_rows (a test's mirror wipe) forgets hull_bounds' memo with
    the row; a fresh row re-syncs the pieces."""
    ship, h = _rigged()
    assert "_native_pieces_state" in ship.__dict__
    forget_row(ship)
    assert "_native_pieces_state" not in ship.__dict__
    nc.register(ship, "Object")
    h2 = _handle(ship)
    hb.sync_native_pieces(ship, ())
    assert len(_h.combat_test_coll_pieces(h2)) == 2


def test_pieces_index_the_pushed_table_when_the_leaf_is_learned_late(
        monkeypatch):
    """Posed BEFORE its leaf was known, so its pose table went to the
    mirror in sorted(poses) order; then the leaf learned and the pieces
    cached. Each tagged piece's slot must name ITS part's entry in the
    table the mirror holds -- not whatever sorted order put there (until
    the next resolve_part_slots, a collision read the wrong part's pose)."""
    from engine.appc import part_pose
    pushed = {}
    real = _h.combat_set_part_poses
    monkeypatch.setattr(
        _h, "combat_set_part_poses",
        lambda h, e: (pushed.__setitem__(h, list(e)), real(h, e))[1])
    ship = ShipClass()
    h = _handle(ship)
    _pose(ship, 1.0)
    # An SPV-forced extra name: sorted() puts it first, posed_part_names
    # after the rig, so the two orders differ.
    art_members.put(ship, poses=dict(art_members.poses(ship),
                                    aaa=part_pose.IDENTITY))
    assert nc._posed_flag(ship) == 1
    # Its detached set already read (any earlier hit or collision test
    # does), so that first read's table re-push is spent before the leaf.
    from engine.appc import part_severance
    part_severance.detached_parts(ship)
    art_members.set_leaf(ship, "birdofprey")
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05),
                                            (*BODY_PT, 0.05)]))
    table = pushed[h]
    tagged = [p[2] for p in ship.__dict__["_hull_bound_spheres"]]
    checked = 0
    for part, row in zip(tagged, _h.combat_test_coll_pieces(h)):
        if part is None:
            assert row[4] == -1
            continue
        assert table[row[4]] == nc._pose_table(ship, [part])[0], part
        checked += 1
    assert checked


def test_pieces_index_the_mirror_table_after_a_rig_order_change(
        monkeypatch):
    """A rig whose order changes (a snapshot, restore or reset) keeps its
    old table in the mirror until the next resolve_part_slots. Pieces
    pushed meanwhile index THAT table (the recorded names), not the new
    posed_part_names order."""
    from engine.appc import articulation
    pushed = {}
    real = _h.combat_set_part_poses
    monkeypatch.setattr(
        _h, "combat_set_part_poses",
        lambda h, e: (pushed.__setitem__(h, list(e)), real(h, e))[1])
    ship, h = _rigged()
    _pose(ship, 1.0)
    old = _h.test_part_state()["slot_names"][h]
    assert len(old) >= 2
    rig = articulation.rig_for("birdofprey")
    # Through the store (C runtime phase 2 Task 16: the C queries read it,
    # never a patch of articulation.rig_for); its push moves no pose table.
    art_members.patch_rig(monkeypatch, "birdofprey", tuple(reversed(rig)))
    assert articulation.posed_part_names(ship) != old
    hb.push_native_pieces(ship)
    table = pushed[h]
    tagged = [p[2] for p in ship.__dict__["_hull_bound_spheres"]]
    checked = 0
    for part, row in zip(tagged, _h.combat_test_coll_pieces(h)):
        if part is not None:
            assert table[row[4]] == nc._pose_table(ship, [part])[0], part
            checked += 1
    assert checked
