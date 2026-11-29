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
pushes the viewed set. ``spawn`` is C too (T20 slice 20-R1): its parent
reads, its tumble draw (gameplay: the C game stream, game_rng.h), the
record and the parent mask.

Chunks are persistent (no timer despawn -- that was the complaint against the
old death sequence), bounded instead by kMaxLiveChunks with oldest-first
eviction, and cleared on mission swap (``clear(destroy)``).
"""
import _dauntless_host as _h

# -- Tuning (Python: turnable live without a rebuild; the tick reads
# kMaxLiveChunks and spawn the other two at each call) ----------------------
kMaxLiveChunks = 32
kChunkSeparationSpeed = 0.15  # GU/s, along parent-centre -> component-centroid
kChunkTumbleRate = 0.4        # rad/s about a random body axis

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


#: THE SPAWN FROM A PARENT (native/src/host/debris_chunks.h; T20 slice
#: 20-R1; the deleted Python's answers are recorded test vectors,
#: tests/fixtures/debris_spawn_vectors.json.gz):
#: `spawn(iid, origin_ship, cells, centroid_gu, radius_gu, parent_mass,
#: parent_occupied_cells)` -> the body for a chunk the native side has
#: already instanced, from its parent (an ObjectClass). `centroid_gu` is
#: BODY frame of the parent; the separation push is that direction rotated
#: into world. Registered immediately; eviction past the cap happens on the
#: next tick, which destroys the evicted instance. The tumble axis is three
#: uniforms from the C game stream (game_rng.h).
spawn = _h.chunk_spawn_from_parent
