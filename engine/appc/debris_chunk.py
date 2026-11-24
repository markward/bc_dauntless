"""Detached hull chunks: persistent, tumbling, COLLIDING debris.

When plating wear cuts a piece off a breakable hull (spec: docs/superpowers/
specs/2026-09-11-breakable-hull-components-design.md and the layered hull
damage specs), the native side has already made a renderer instance that
draws only that piece (host_io.hull_split_parts). This module is the BODY:
position, orientation, velocity, tumble, mass and radius, registered with the
collision system so a chunk can be struck and can strike. Deliberately NOT a
ShipClass -- it carries exactly the surface collisions._resolve_body reads.
combat.apply_hit on a chunk only REPORTS the hit (THE DAMAGE ENTRY takes a
row-less target first, damage.h apply_hit_rowless: HIT_PRESENT, then
ET_WEAPON_HIT): a chunk never takes damage and never dies.

NATIVE (native App layer Stage 11+12 Task C2; spec docs/superpowers/specs/
2026-11-20-native-app-stage11-12-design.md §6.2 C2, ruling 19; C runtime
phase 2 Task 12). A chunk is a native object: its RECORD is a row of the
collision store (native/src/host/debris_chunks.h) -- the pose the native
collision step reads IS the chunk -- and ``DebrisChunk`` is the shadow of
``_dauntless_host.DebrisChunkBase``, whose struct holds the record's key
while live and its released copy after, and whose methods are the native
type's own (a chunk is no BC class: no method-table entries). Its
``__dict__`` holds only the Python-object slots (``iid``, ``_origin_ref``,
``_cset``). The record's other fields are read and written through
``_h.chunk_row`` / ``_h.chunk_set``. ``_h.chunks_tick(dt)`` is the per-frame
tick (cap eviction with the render instance's destroy, the integration, the
parent mask's release, the transform push in the viewed set's coordinates
with the hide outside the viewed frame), called by host_loop right after it
pushes the viewed set. ``spawn`` stays Python: its parent reads and its
tumble draw (gameplay: the C game stream, game_rng.h) are made here, then
the record is registered.

Chunks are persistent (no timer despawn -- that was the complaint against the
old death sequence), bounded instead by kMaxLiveChunks with oldest-first
eviction, and cleared on mission swap (``clear(destroy)``).
"""
import math

import _dauntless_host as _h

from engine.appc import collision_state
from engine.appc.math import TGPoint3, TGMatrix3

# -- Tuning (Python: turnable live without a rebuild; the tick reads
# kMaxLiveChunks at each call) ----------------------------------------------
kMaxLiveChunks = 32
kChunkSeparationSpeed = 0.15  # GU/s, along parent-centre -> component-centroid
kChunkTumbleRate = 0.4        # rad/s about a random body axis

_next_obj_id = 0x7C000000     # far above any SDK ObjID band

# The live chunks, oldest first (the native table's order).
live = _h.chunks_live
# Release every chunk; with destroy=True destroy its render instance too.
clear = _h.chunks_clear


def _xyz(p):
    return (p.x, p.y, p.z)


# The Python record fields the native record replaced (Stage 11+12 Task C2).
# A write of one would land in the chunk's __dict__ and move nothing: it is
# refused. (Not __slots__: the native type keeps CPython's own __dict__ for
# the Python-object slots, and the engine reads it.)
_DELETED_RECORD_NAMES = frozenset((
    "_loc", "_vel", "_rot", "_current_angular_velocity", "_containing_set",
    "_frame_hidden", "mass"))


class DebrisChunk(_h.DebrisChunkBase):
    """The record's GetWorldLocation is the PIECE's centre (the component
    centroid in world space), not the parent's origin. The renderer instance
    shares the parent's model, whose origin is the ship's origin, so the
    native tick places the mesh at `loc - R . centroid` each frame: the
    centroid then lands exactly on `loc`, and the tumble rotates the piece
    about itself. With `loc` at the model origin instead, a nacelle whose
    centroid sits 2 GU out swept a 2 GU circle at ~0.8 GU/s -- an orbit, not
    a tumble -- and its collision sphere sat 2 GU away from the visible
    piece.

    Constructing one registers its record and makes it live (the newest).
    The parent is held by weakref (a chunk outlives its parent by design,
    spec §8 "parent death"; a strong ref would pin a dead ship and its
    transform slot). The symmetric pair mask collisions read
    (collision_state.disabled_ids) starts empty; spawn() sets the parent's
    id in it, and the tick empties it once the chunk is clear of the parent
    (it is born INSIDE its parent's sphere and recedes at
    kChunkSeparationSpeed, so without it the grind channel abrades the
    parent for the ~20 s it takes to clear)."""

    def __setattr__(self, name, value):
        if name in _DELETED_RECORD_NAMES:
            raise AttributeError(
                "DebrisChunk.%s is the native record's (read and write it "
                "through the getters / _h.chunk_set)" % name)
        super().__setattr__(name, value)

    def __init__(self, iid, origin_ship, component_cells, mass, radius,
                 scale, centroid_body, loc, rot, vel, angular, obj_id):
        from engine.host_loop import BC_MODEL_SCALE
        self.iid = iid
        scale = float(scale)
        _h.chunk_spawn(
            self, iid, origin_ship, int(component_cells), float(mass),
            float(radius), scale,
            None if centroid_body is None else _xyz(centroid_body),
            _xyz(loc), rot.as_tuple(), _xyz(vel),
            None if angular is None else _xyz(angular), obj_id, None,
            BC_MODEL_SCALE * scale)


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
