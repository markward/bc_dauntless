"""Frozen oracle: the deleted Python debris_chunk.spawn and _copy_rot
(engine/appc/debris_chunk.py, copied verbatim from 11695a8a6), the
specification the C body (native/src/host/debris_chunks.h THE SPAWN FROM A
PARENT) is diffed against (tests/unit/test_debris_spawn_native.py). Never
imported by engine/.

The one change: the ObjID counter is this module's own (`_next_obj_id`),
so a differential compares the C id's step, not its value.
"""
import math

import _dauntless_host as _h

from engine.appc import collision_state
from engine.appc.debris_chunk import (  # noqa: F401 (the names it reads)
    DebrisChunk, kChunkSeparationSpeed, kChunkTumbleRate)
from engine.appc.math import TGPoint3, TGMatrix3

_next_obj_id = 0x7C000000     # far above any SDK ObjID band


def spawn(iid, origin_ship, cells, centroid_gu, radius_gu,
          parent_mass, parent_occupied_cells):
    """Create the body for a chunk the native side has already instanced.
    `centroid_gu` is BODY frame of the parent; the separation push is that
    direction rotated into world. Registered immediately; eviction past the
    cap happens on the next tick, which destroys the evicted instance. The
    tumble axis is three uniforms from the C game stream (game_rng.h)."""
    global _next_obj_id
    ploc = origin_ship.GetWorldLocation()
    rot = origin_ship.GetWorldRotation()
    pv = origin_ship.GetVelocity()

    centroid = TGPoint3(*centroid_gu)
    world_c = TGPoint3(centroid.x, centroid.y, centroid.z)
    world_c.MultMatrixLeft(rot)                       # body -> world
    # The chunk's centre is the PIECE's centre, not the parent's origin.
    loc = TGPoint3(ploc.x + world_c.x, ploc.y + world_c.y, ploc.z + world_c.z)

    n = math.sqrt(world_c.x * world_c.x + world_c.y * world_c.y + world_c.z * world_c.z)
    if n > 1e-6:
        push = TGPoint3(world_c.x / n, world_c.y / n, world_c.z / n)
    else:
        push = TGPoint3(0.0, 0.0, 0.0)
    vel = TGPoint3(pv.x + push.x * kChunkSeparationSpeed,
                   pv.y + push.y * kChunkSeparationSpeed,
                   pv.z + push.z * kChunkSeparationSpeed)

    ax = TGPoint3(_h.rng_uniform(-1, 1), _h.rng_uniform(-1, 1),
                  _h.rng_uniform(-1, 1))
    an = math.sqrt(ax.x * ax.x + ax.y * ax.y + ax.z * ax.z) or 1.0
    angular = TGPoint3(ax.x / an * kChunkTumbleRate,
                       ax.y / an * kChunkTumbleRate,
                       ax.z / an * kChunkTumbleRate)

    frac = (float(cells) / float(parent_occupied_cells)) if parent_occupied_cells else 0.0
    mass = max(1.0, float(parent_mass) * frac)

    _next_obj_id += 1
    chunk = DebrisChunk(iid, origin_ship, cells, mass, radius_gu,
                        float(origin_ship.GetScale()) if hasattr(origin_ship, "GetScale") else 1.0,
                        centroid, loc, _copy_rot(rot), vel, angular, _next_obj_id)
    # Class lookup, not getattr on the instance: an unimplemented BC method
    # is an explicit stub (engine/core/app_surface.py), and a fake parent in
    # a test may carry no ObjID at all.
    if getattr(type(origin_ship), "GetObjID", None) is not None:
        collision_state.set_disabled_ids(
            chunk, frozenset((origin_ship.GetObjID(),)))
    from engine.core.ids import implements
    if implements(origin_ship, "GetContainingSet"):
        _h.chunk_set(chunk, "set", origin_ship.GetContainingSet())
    return chunk


def _copy_rot(rot):
    m = TGMatrix3()
    for c in range(3):
        col = rot.GetCol(c)
        m.SetCol(c, TGPoint3(col.x, col.y, col.z))
    return m
