"""Collision-owned state (overlay, SetCollisionsOn, disabled ids) lives in
the C++ CollisionStore; engine.appc.collision_state is the only way in."""
import gc

import pytest

from engine.appc import collision_state as cs
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from tests.helpers.one_set import share_one_set

import _dauntless_host as _h


def test_overlay_absent_until_added():
    s = ShipClass()
    assert cs.overlay(s) is None
    cs.add_overlay(s, 1.0, 0.0, -2.0)
    o = cs.overlay(s)
    assert (o.x, o.y, o.z) == (1.0, 0.0, -2.0)
    assert "_collision_velocity" not in s.__dict__


def test_add_overlay_is_x_plus_dx():
    s = ShipClass()
    cs.set_overlay(s, TGPoint3(0.1, 0.2, 0.3))
    cs.add_overlay(s, -(0.7 * 0.3), 0.0, 0.0)
    assert cs.overlay(s).x == 0.1 + -(0.7 * 0.3)


def test_set_collisions_on_forwards():
    s = ShipClass()
    s.SetCollisionsOn(0)
    assert cs.collisions_on(s) is False
    assert s.CanCollide() == 0
    assert "_collisions_on" not in s.__dict__


def test_enable_collisions_with_is_symmetric_by_reader():
    a, b = ShipClass(), ShipClass()
    a.EnableCollisionsWith(b, 0)
    assert b.GetObjID() in cs.disabled_ids(a)
    a.EnableCollisionsWith(b, 1)
    assert b.GetObjID() not in cs.disabled_ids(a)


def test_chunk_keys():
    from engine.appc import debris_chunk as dc
    p = ShipClass()
    p.SetRadius(3.0)
    p.SetMass(120.0)
    share_one_set(p)
    c = dc.spawn(5, p, 200, (1.0, 0.0, 0.0), 0.5,
                 parent_mass=120.0, parent_occupied_cells=1000)
    assert "_ckey" in c.__dict__
    assert cs.disabled_ids(c) == frozenset((p.GetObjID(),))
    k = cs.key_of(c)
    cs.release_chunk(c)
    assert _h.combat_coll_get(*k) == (False, 0.0, 0.0, 0.0, True, ())


def test_reset_mission_state_clears_collision_store():
    from engine import host_loop
    s = ShipClass()
    cs.add_overlay(s, 1.0, 2.0, 3.0)
    s.SetCollisionsOn(0)
    k = cs.key_of(s)
    assert k is not None
    host_loop.reset_mission_state()
    assert _h.combat_coll_get(*k) == (False, 0.0, 0.0, 0.0, True, ())


def test_reset_mission_state_zeroes_native_collision_counts():
    """The profiler's `collisions native:` line counts per mission, as
    `ai native:` does: a swap starts it from zero."""
    from engine import host_loop
    from engine.appc import native_collisions
    native_collisions._counts["python_frames"] = 3
    native_collisions._counts["asks"] = 2
    native_collisions._ask_reasons["test"] = 2
    host_loop.reset_mission_state()
    c = native_collisions.counts()
    assert c["python_frames"] == 0 and c["asks"] == 0
    assert c["ask_reasons"] == {}


def test_unregistered_row_forgets_state():
    from engine.appc import native_combat as nc
    s = ShipClass()
    cs.add_overlay(s, 1.0, 2.0, 3.0)
    k = cs.key_of(s)
    assert _h.combat_coll_get(*k)[0] is True
    from engine.core import ids
    ids.unregister(s.GetObjID())    # drop the id registry's strong ref
    del s
    gc.collect()
    nc.drain()
    assert _h.combat_coll_get(*k) == (False, 0.0, 0.0, 0.0, True, ())


def test_keyless_double_keeps_values_in_its_dict():
    class Bare:
        pass
    o = Bare()
    assert cs.key_of(o) is None
    cs.add_overlay(o, 1.0, 0.0, 0.0)
    assert o.__dict__["_collision_velocity"].x == 1.0
    cs.set_collisions_on(o, False)
    assert cs.collisions_on(o) is False
    cs.set_collision_with(o, 7, False)
    assert cs.disabled_ids(o) == frozenset((7,))


def test_dropped_row_hands_state_back():
    from engine.appc import native_combat as nc
    s, peer = ShipClass(), ShipClass()
    cs.add_overlay(s, 1.0, 2.0, 3.0)
    s.SetCollisionsOn(0)
    s.EnableCollisionsWith(peer, 0)
    nc._drop(s)
    assert "_nslot" not in s.__dict__
    o = cs.overlay(s)
    assert (o.x, o.y, o.z) == (1.0, 2.0, 3.0)
    assert cs.collisions_on(s) is False
    assert s.CanCollide() == 0
    assert cs.disabled_ids(s) == frozenset((peer.GetObjID(),))


def test_release_chunk_drops_key():
    from engine.appc import debris_chunk as dc
    p = ShipClass()
    p.SetRadius(3.0)
    p.SetMass(120.0)
    share_one_set(p)
    c = dc.spawn(5, p, 200, (1.0, 0.0, 0.0), 0.5,
                 parent_mass=120.0, parent_occupied_cells=1000)
    cs.release_chunk(c)
    assert "_ckey" not in c.__dict__
