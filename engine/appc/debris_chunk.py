"""Detached hull chunks: persistent, tumbling, COLLIDING debris.

When plating wear cuts a piece off a breakable hull (spec: docs/superpowers/
specs/2026-09-11-breakable-hull-components-design.md and the layered hull
damage specs), the native side has already made a renderer instance that
draws only that piece (host_io.hull_split_parts). This module is the BODY:
position, orientation, velocity, tumble, mass and radius, registered with the
collision system so a chunk can be struck and can strike. Deliberately NOT a
ShipClass -- it carries exactly the surface collisions._resolve_body reads,
and GetHull() returns None so combat.apply_hit on a chunk is a no-op: it
never takes damage and never dies.

NATIVE (native App layer Stage 11+12 Task C2; spec docs/superpowers/specs/
2026-11-20-native-app-stage11-12-design.md §6.2 C2, ruling 19). A chunk is a
RECORD in the collision store (native/src/host/debris_chunks.h): the pose the
native collision step reads IS the chunk. ``DebrisChunk`` is a thin class
whose getters are C method descriptors over that record
(native/src/host/methods/debris.def); ``_h.chunks_tick(dt)`` is the per-frame tick (cap
eviction with the render instance's destroy, the integration, the parent
mask's release, the transform push in the viewed set's coordinates with the
hide outside the viewed frame), called by host_loop right after it pushes
the viewed set. ``spawn`` stays Python: its parent reads and its tumble draw
(gameplay: the C game stream, game_rng.h) are made here, then the record is
registered.

Chunks are persistent (no timer despawn -- that was the complaint against the
old death sequence), bounded instead by kMaxLiveChunks with oldest-first
eviction, and cleared on mission swap (``clear(destroy)``).
"""
import math

import _dauntless_host as _h

from engine.appc import c_getters as _c_getters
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


class DebrisChunk:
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

    def __init__(self, iid, origin_ship, component_cells, mass, radius,
                 scale, centroid_body, loc, rot, vel, angular, obj_id):
        from engine.host_loop import BC_MODEL_SCALE
        self.iid = iid
        self.component_cells = int(component_cells)
        scale = float(scale)
        _h.chunk_spawn(
            self, iid, origin_ship, self.component_cells, float(mass),
            float(radius), scale,
            None if centroid_body is None else _xyz(centroid_body),
            _xyz(loc), rot.as_tuple(), _xyz(vel),
            None if angular is None else _xyz(angular), obj_id, None,
            BC_MODEL_SCALE * scale)

    @property
    def origin_ship(self):
        return self.__dict__["_origin_ref"]()

    # The record's numbers under the names the body had (read by tests,
    # collisions._resolve_body's getattr of the tumble, the R2 recorder).
    @property
    def mass(self):
        return self.GetMass()

    @property
    def radius(self):
        return self.GetRadius()

    @property
    def scale(self):
        return self.GetScale()

    @property
    def _loc(self):
        return self.GetWorldLocation()

    @_loc.setter
    def _loc(self, p):
        _h.chunk_set(self, "loc", _xyz(p))

    @property
    def _rot(self):
        return self.GetWorldRotation()

    @property
    def _vel(self):
        return self.GetVelocity()

    @_vel.setter
    def _vel(self, v):
        _h.chunk_set(self, "vel", _xyz(v))

    @property
    def _current_angular_velocity(self):
        """Body frame, the slot name ship_motion uses, so
        collisions._resolve_body picks it up for the contact-point
        velocity. None when the chunk has no tumble."""
        ang = _h.chunk_row(self)[3]
        return None if ang is None else TGPoint3(*ang)

    @_current_angular_velocity.setter
    def _current_angular_velocity(self, w):
        _h.chunk_set(self, "ang", None if w is None else _xyz(w))

    @property
    def _containing_set(self):
        """The set the piece's coordinates are expressed in: its parent's,
        at the moment of severance. Collision pairing is gated on FRAME
        (engine.systems.frames), so a chunk with no set strikes nothing.
        Stamped by spawn(); None for a parent in no set."""
        return self.GetContainingSet()

    @_containing_set.setter
    def _containing_set(self, pSet):
        _h.chunk_set(self, "set", pSet)

    @property
    def _frame_hidden(self):
        """True while the tick has hidden the instance because the chunk's
        set is outside the viewed frame; visibility is pushed only on a
        change."""
        return _h.chunk_row(self)[4]

    @_frame_hidden.setter
    def _frame_hidden(self, hidden):
        _h.chunk_set(self, "frame_hidden", bool(hidden))

    # -- the rest of the surface collisions._resolve_body reads -------------
    def IsImmobile(self): return False
    def GetHull(self): return None   # no hull: apply_hit is a no-op on us


_c_getters.install(DebrisChunk)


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
        chunk._containing_set = origin_ship.GetContainingSet()
    return chunk


def _copy_rot(rot):
    m = TGMatrix3()
    for c in range(3):
        col = rot.GetCol(c)
        m.SetCol(c, TGPoint3(col.x, col.y, col.z))
    return m
