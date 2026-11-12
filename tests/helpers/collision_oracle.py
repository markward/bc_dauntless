"""THE FROZEN ORACLE of the native collision step (native App layer,
Stage 1; spec docs/superpowers/specs/
2026-11-12-native-app-stage1-collisions-design.md section 5).

A verbatim copy of the Python collision LOOP as it stood when the native step
(native/src/combat/src/collision_step.cc, driven by
engine/appc/native_collisions.py) replaced it: ``tick_collisions``,
``resolve_collisions``, ``_apply_overlay_all``, ``_candidate_pairs`` and
``iter_collidables``. The per-pair helpers (``_resolve_body``,
``_respond_pair`` and what they call) are NOT copied: they are imported from
``engine.appc.collisions``, where they stay (the native step's ASK path calls
``_respond_pair`` itself; design section 6 call 9).

FROZEN: nothing here is maintained alongside the engine. It is the reference
the bit-exact differential (tests/helpers/collision_diff.py,
tests/integration/test_native_collisions_differential.py) compares the native
step against. ⚠️ A change to the native step's behaviour changes this oracle
IN THE SAME COMMIT, or the differential no longer proves anything.
"""
import math

from engine.appc import collision_state
from engine.appc.collisions import (
    COLLISION_DECAY_TAU,
    _collision_disabled_ids,
    _collisions_enabled,
    _overlay_vec,
    _resolve_body,
    _respond_pair,
    _shielded_against_rocks,
    kBroadphaseMinCellGU,
)
from engine.appc.math import TGPoint3

_BROADPHASE = True


def _apply_overlay_all(objects, dt: float) -> None:
    """Consume each object's collision overlay: displace by overlay*dt and
    decay the overlay toward zero. Objects that never collided have no
    _collision_velocity attribute and are skipped (byte-identical).

    Reads the overlay via _overlay_vec (obj.__dict__ lookup) rather than
    getattr(..., None): TGObject.__getattr__ returns a truthy stub for unknown
    attributes, so getattr would never see the None sentinel."""
    decay = math.exp(-dt / COLLISION_DECAY_TAU)
    for o in objects:
        cv = _overlay_vec(o)
        if cv is None or not (cv.x or cv.y or cv.z):
            continue
        p = o.GetTranslate()
        o.SetTranslateXYZ(p.x + cv.x * dt, p.y + cv.y * dt, p.z + cv.z * dt)
        collision_state.set_overlay(
            o, TGPoint3(cv.x * decay, cv.y * decay, cv.z * decay))


def _candidate_pairs(positions, radii, sets):
    """Index pairs (i < k) that could touch, in the same order the old
    all-pairs nested loop produced (sorted).

    Same set: a uniform spatial hash. The cell size is
    ``max(kBroadphaseMinCellGU, 2 x the largest radius in that set)`` -- any
    pair that can overlap is at most ``ra + rb <= 2 * rmax`` apart (rmax the
    largest radius in the set), so such a pair's cells differ by at most one
    step on each axis and the 3x3x3 neighbourhood always covers it. `radii`
    here is each body's whole-model bounding radius as drawn (world_radius,
    i.e. GetRadius()), the same quantity _respond_pair's broad phase
    and _deepest_piece_overlap's culls both key off (the per-body boundary
    shrink is <= 1, so it only ever SHRINKS the effective reach from there),
    so bucketing on it stays conservative.

    Different sets: always a candidate -- resolve_collisions' own
    frames.offset_between check decides afterwards whether the pair is even
    comparable, exactly as it did before broadphase existed.

    A non-finite coordinate (NaN or +-inf) cannot be floor-divided into a
    cell index -- `int(nan // cell)` raises ValueError, `int(inf // cell)`
    raises OverflowError, and the old all-pairs loop never crashed on either
    (a NaN/inf distance compare just evaluates to a normal True/False). Such
    a body is pulled out of the grid and paired against every other body in
    its set instead: conservative (a superset of whatever the grid would
    have found had the position been sane), and it can never silently drop a
    pair the old loop would have reached."""
    n = len(positions)
    if not _BROADPHASE:
        return [(i, k) for i in range(n) for k in range(i + 1, n)]
    by_set: dict = {}
    for i, s in enumerate(sets):
        by_set.setdefault(s, []).append(i)
    pairs = set()
    for idxs in by_set.values():
        if len(idxs) < 2:
            continue
        finite_idxs = []
        nonfinite_idxs = []
        for i in idxs:
            p = positions[i]
            if math.isfinite(p[0]) and math.isfinite(p[1]) and math.isfinite(p[2]):
                finite_idxs.append(i)
            else:
                nonfinite_idxs.append(i)
        cell = max(kBroadphaseMinCellGU, 2.0 * max(radii[i] for i in idxs))
        grid: dict = {}
        for i in finite_idxs:
            p = positions[i]
            key = (int(p[0] // cell), int(p[1] // cell), int(p[2] // cell))
            grid.setdefault(key, []).append(i)
        for (cx, cy, cz), members in grid.items():
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        other = grid.get((cx + dx, cy + dy, cz + dz))
                        if not other:
                            continue
                        for i in members:
                            for k in other:
                                if i < k:
                                    pairs.add((i, k))
        for i in nonfinite_idxs:
            for k in idxs:
                if i != k:
                    pairs.add((min(i, k), max(i, k)))
    keys = list(by_set.keys())
    for a in range(len(keys)):
        for b in range(a + 1, len(keys)):
            for i in by_set[keys[a]]:
                for k in by_set[keys[b]]:
                    pairs.add((min(i, k), max(i, k)))
    return sorted(pairs)


def resolve_collisions(objects, ship_instances=None, dt: float = 0.0):
    """Snapshot every object into a _Body and resolve all unordered pairs.
    Returns the list of collision tuples from _respond_pair (for tests /
    debugging). De-penetration mutates positions in place; with n small and
    overlaps rare, later pairs reading slightly stale centres self-corrects
    next frame (spec §4).

    Positions for the initial snapshot are fetched in one bulk call — nothing
    between the old per-object GetWorldLocation() reads and this point writes
    any object's transform (_apply_overlay_all, which does write positions,
    already ran in tick_collisions before objects reached here; de-penetration
    inside _respond_pair happens strictly after every body is snapshotted), so
    hoisting the reads to a single batch changes only the number of boundary
    crossings, not the values observed."""
    from engine.appc.transform_store import get_store
    from engine.systems import frames
    objects = list(objects)
    # Only store-backed objects (ObjectClass allocates `_xform` in __init__)
    # go through the bulk fetch. A DebrisChunk keeps its own TGPoint3 and
    # has no slot -- reading `o._xform` on one raised AttributeError here,
    # inside tick_collisions, which host_loop.run() does not guard, so the
    # first severed chunk took the whole frame loop down. __dict__ probe,
    # not hasattr: TGObject.__getattr__ vends a truthy _Stub for any unknown
    # name, which would hand get_positions a non-handle.
    stored = [o for o in objects if "_xform" in o.__dict__]
    positions = get_store().get_positions([o._xform for o in stored])
    by_id = {id(o): TGPoint3(*p) for o, p in zip(stored, positions)}
    bodies = [_resolve_body(o, by_id.get(id(o))) for o in objects]
    sets = [frames.containing_set(o) for o in objects]
    # offset_between resolved once per distinct (set_a, set_b) per call, not
    # once per object PAIR (~2 us each, and pairs grow quadratically with the
    # collidables Plan 3 adds) -- the projectiles.update_all per-call cache.
    offsets: dict = {}
    hits = []
    pos_list = [(b.center.x, b.center.y, b.center.z) for b in bodies]
    radii = [b.radius for b in bodies]   # world_radius, read once in _resolve_body; >= the contact radius _respond_pair tests
    # A shielded ship meets a rock at its shield bubble, which can reach past
    # the hull sphere (Galaxy forward semi-axis 5.58 vs sphere 4.03), so
    # bucket it on a radius that bounds the bubble too. Only the broadphase
    # sees this -- the _Body's own radius (contact geometry) is untouched --
    # and only when a rock is present, so ship-only scenes are unchanged.
    from engine.rocks.rock import is_rock
    if any(is_rock(b.obj) for b in bodies):
        from engine.appc.combat import _hull_box_for, bubble_bound_radius
        for i, b in enumerate(bodies):
            if (_shielded_against_rocks(b.obj)
                    and _hull_box_for(b.obj) is not None):
                radii[i] = max(radii[i], bubble_bound_radius(b.obj))
    for i, k in _candidate_pairs(pos_list, radii, sets):
        a_obj, b_obj = bodies[i].obj, bodies[k].obj
        # Different frames never interact: a planet left standing in the
        # set you warped out of is not where your ship is, whatever the
        # numbers say. One frame (the same set, or two regions of one
        # system) compares in A's set-local coordinates.
        key = (sets[i], sets[k])
        if key in offsets:
            b_offset = offsets[key]
        else:
            b_offset = offsets[key] = frames.offset_between(*key)
        if b_offset is None:
            continue
        # Per-pair mask (DamageableObject.EnableCollisionsWith). Symmetric:
        # either side disabling the other exempts the pair.
        if (b_obj.GetObjID() in _collision_disabled_ids(a_obj)
                or a_obj.GetObjID() in _collision_disabled_ids(b_obj)):
            continue
        hit = _respond_pair(bodies[i], bodies[k], ship_instances, dt,
                            b_offset=b_offset)
        if hit is not None:
            hits.append(hit)
    return hits


def iter_collidables():
    """Yield every collidable across all active sets: ships and asteroids
    (ShipClass) plus planets/moons/suns (Planet). isinstance filtering (not
    hasattr) is required — set membership includes _NamedStub objects whose
    __getattr__ answers True to any hasattr probe (see ship_iter.py)."""
    import App
    from engine.appc.ship_iter import iter_set_objects
    from engine.appc.ships import ShipClass
    from engine.appc.planet import Planet
    for pSet in App.g_kSetManager._sets.values():
        for obj in iter_set_objects(pSet):
            if isinstance(obj, (ShipClass, Planet)) and obj.GetRadius() > 0.0:
                yield obj
    # Detached hull chunks are bodies too: they can be struck and can
    # strike. Not ShipClass on purpose -- see debris_chunk.py.
    from engine.appc import debris_chunk
    for chunk in debris_chunk.live():
        yield chunk


def tick_collisions(dt: float, ship_instances=None):
    """Per-frame entry point: consume overlays for every collidable, then
    detect + resolve all overlapping pairs. Returns the list of collision
    tuples. Call once per render frame after motion + player input have run.

    When the dev-only Disable Collisions toggle is active, existing knockback
    overlays still decay (above) but no new pair is detected or resolved, so
    impulse, de-penetration, and collision damage are all suppressed. An
    object with SetCollisionsOn(0) gets the same treatment individually: it is
    excluded from pair resolution but its existing overlay still plays out."""
    objects = list(iter_collidables())
    _apply_overlay_all(objects, dt)
    from engine.dev_combat_cheats import disable_collisions_active
    if disable_collisions_active():
        return []
    return resolve_collisions([o for o in objects if _collisions_enabled(o)],
                              ship_instances=ship_instances, dt=dt)
