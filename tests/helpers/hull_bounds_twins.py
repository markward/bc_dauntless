"""Python readers of a ship's cached hull pieces (moved out of
engine/appc/hull_bounds.py in hygiene Task 5, unchanged but for
`bound_radius`'s memo, below).

Collision runs the C port (native/src/combat/src/collision_geometry.cc
hull_spheres_near) over the pieces engine/appc/hull_bounds.py caches and
pushes; no engine code reads them through Python any more. These are the
tests' reference: `hull_spheres_world` is the world-frame full set the tests
hold `hull_spheres_near`'s body-frame cull and `bound_radius` against.
Twin-only: no test holds `hull_spheres_near` here against the C port, and
`bound_radius` has no C counterpart (dead logic: it goes with its tests).

`bound_radius` memoised its unscaled answer on the ship (and
cache_hull_bound_spheres dropped that memo on a re-cache). Here it computes
every call: the same answer, as the pieces and the rig it reads never change
between calls.
"""
from engine.appc.hull_bounds import _ATTR
from engine.appc.math import TGPoint3


def hull_spheres_world(ship) -> list:
    """`ship`'s hull pieces as ``[(TGPoint3 centre, radius), ...]`` in world
    space, or ``[]`` when it has none.

    Offsets are body-frame, so they are rotated by the ship's world rotation —
    without that every piece sits in the wrong place the moment a ship turns.
    Scale is applied to both centre and radius: DockWithStarbase shrinks the
    player to fit through the bay doors, and the pieces must shrink with it.
    """
    cached = ship.__dict__.get(_ATTR)
    if not cached:
        return []
    loc = ship.GetWorldLocation()
    R = ship.GetWorldRotation()
    scale = float(ship.GetScale())
    from engine.appc.part_severance import is_detached
    from engine.appc import articulation
    out = []
    for (cx, cy, cz), r, part in cached:
        if part is not None and is_detached(ship, part):
            continue                           # severed: no longer collides
        if part is not None:
            # Body frame, ship units, in and out. Identity at rest and for an
            # unrigged hull, so an untagged piece costs one None compare.
            # `part` is passed through: the tag was decided once at cache
            # time, and re-deriving it here would cost a full sorted distance
            # scan over every box on the hull, per piece, per frame.
            cx, cy, cz = articulation.part_transform_point(
                ship, (cx, cy, cz), part=part)
        v = TGPoint3(cx * scale, cy * scale, cz * scale)
        v.MultMatrixLeft(R)                    # body -> world
        out.append((TGPoint3(loc.x + v.x, loc.y + v.y, loc.z + v.z), r * scale))
    return out


def hull_spheres_near(ship, center, radius) -> list:
    """`ship`'s hull pieces that reach within `radius` of world point `center`,
    as ``[(TGPoint3 centre, radius), ...]``. Empty when it has no pieces, or
    when none of them are near.

    Same answer as filtering `hull_spheres_world`, arrived at cheaply. A hull
    decomposes into up to `kMaxHullBoundLeaves` pieces (128; a FedStarbase uses
    all of them), and the per-piece cost that matters is the matrix multiply
    and TGPoint3 that put a piece in world space — not the compare that
    follows. So the rejection happens FIRST, in the ship's own body frame: one
    inverse transform of the query point, then plain arithmetic per piece, and
    only survivors are transformed out.

    The inverse is the transpose, which is exact because a ship's world
    rotation is orthonormal (`AlignToVectors` builds an orthonormal basis).
    Being a rigid transform it also preserves distance, so the body-frame
    compare and the world-frame one accept exactly the same pieces.

    A piece tagged with an articulated part is moved into that part's live
    pose FIRST, before the reject — see tests/unit/test_hull_bounds_parts.py::
    test_hull_spheres_near_ACCEPTS_a_piece_at_its_MOVED_position. Untagged
    pieces, which are the overwhelming majority on every hull and all of them
    on an unrigged one, take exactly the path they took before.
    """
    cached = ship.__dict__.get(_ATTR)
    if not cached:
        return []
    loc = ship.GetWorldLocation()
    R = ship.GetWorldRotation()
    scale = float(ship.GetScale())
    # World -> body: R^T · (center - loc). Row-major, so R^T's rows are R's
    # columns, and each component is a column dotted with the offset.
    dx, dy, dz = center.x - loc.x, center.y - loc.y, center.z - loc.z
    qx = R.m00 * dx + R.m10 * dy + R.m20 * dz
    qy = R.m01 * dx + R.m11 * dy + R.m21 * dz
    qz = R.m02 * dx + R.m12 * dy + R.m22 * dz

    from engine.appc.part_severance import is_detached
    from engine.appc import articulation
    out = []
    for (cx, cy, cz), r, part in cached:
        if part is not None and is_detached(ship, part):
            continue                           # severed: no longer collides
        if part is not None:
            # BEFORE the reject below, not after: the compare happens in the
            # ship's body frame, so a moved piece tested at its REST centre
            # would be rejected and never returned. `part` passed through --
            # see hull_spheres_world.
            cx, cy, cz = articulation.part_transform_point(
                ship, (cx, cy, cz), part=part)
        # Body-frame piece centre at the ship's live scale.
        sx, sy, sz = cx * scale, cy * scale, cz * scale
        ex, ey, ez = sx - qx, sy - qy, sz - qz
        reach = radius + r * scale
        if ex * ex + ey * ey + ez * ez > reach * reach:
            continue
        v = TGPoint3(sx, sy, sz)
        v.MultMatrixLeft(R)                    # body -> world
        out.append((TGPoint3(loc.x + v.x, loc.y + v.y, loc.z + v.z), r * scale))
    return out


def _rig_parts_by_name(ship, cached) -> dict:
    """{part name: ArticulatedPartProperty} for `ship`, or {} when no cached
    piece carries a tag."""
    if not any(part is not None for _c, _r, part in cached):
        return {}
    from engine.appc import articulation
    return {p.GetName(): p
            for p in articulation.rig_for(articulation.leaf_for(ship))}


def _travel_reach(part, centre) -> float:
    """An upper bound on |centre| over EVERY position the piece can reach,
    with `centre` the piece's REST centre in body frame, ship units.

    A conservative bound, not an exact maximum, because a transition can be
    interrupted at any `u` and restarted from wherever the part is (spec
    2026-09-25 §4.1, §10), so the reachable set is not one arc between two
    states. With anchor `a` (the body origin when unauthored, as the
    articulation step uses) and `P` ranging over IDENTITY and every authored state's pose:

      * the anchor only ever travels in STRAIGHT lines between positions it
        already occupies, starting from `a` (the NIF pose), so it stays
        inside the convex hull of its end positions {P.a}: |anchor(u)| <=
        max |P.a|;
      * the piece is `R(u).(centre - a) + anchor(u)`, and rotation preserves
        |centre - a|;

    so |x(u)| <= |centre - a| + max |P.a|. The per-pose end positions
    max |P.centre| are included too (they are always reached, and can be the
    larger term when the anchor is far from the piece). The larger of the two
    encloses every reachable position.

    A part with no authored state never moves: |centre|.
    """
    from engine.appc import part_pose
    states = part.authored_states()
    if not states:
        return _norm(centre)
    poses = [part_pose.IDENTITY] + [part.pose_for(s) for s in states]
    a = part.anchor or (0.0, 0.0, 0.0)
    ends = max(_norm(part_pose.apply(P, centre)) for P in poses)
    arm = _norm((centre[0] - a[0], centre[1] - a[1], centre[2] - a[2]))
    swing = arm + max(_norm(part_pose.apply(P, a)) for P in poses)
    return max(ends, swing)


def _norm(p) -> float:
    return (p[0] * p[0] + p[1] * p[1] + p[2] * p[2]) ** 0.5


def bound_radius(ship) -> float:
    """Radius about ``ship``'s origin that CONTAINS every cached hull piece,
    at the ship's current scale. 0.0 when it has no pieces.

    A gate on the whole body before expanding it into pieces is only sound if
    the radius really encloses them, and ``GetRadius()`` does NOT: a ship
    whose hardpoint script authored a radius keeps the AUTHORED one, which
    has no guaranteed relationship to the model geometry the pieces come
    from.

    max(|centre| + r) over the pieces. A TAGGED piece MOVES, so its rest
    centre is not its furthest reach: `_travel_reach` bounds |centre| over
    every pose the part can pass through, interrupted transitions included,
    not just at the authored ends (the far point of a swing can fall
    mid-travel -- see tests/unit/test_hull_bounds_parts.py::
    WING_MID_TRAVEL_PT, where the endpoints understate by 1.3%).

    Deliberately NOT a function of the ship's live pose, and counts a
    SEVERED part's pieces too (a gate is allowed to be generous; pinned by
    tests/unit/test_hull_bounds_parts.py::
    test_bound_radius_still_counts_a_severed_part). Multiplied by the live
    GetScale(), so a rescaled ship stays right.
    """
    cached = ship.__dict__.get(_ATTR)
    if not cached:
        return 0.0
    parts = _rig_parts_by_name(ship, cached)
    r_unscaled = 0.0
    for (cx, cy, cz), r, part in cached:
        p = parts.get(part)
        if p is None:
            reach = (cx * cx + cy * cy + cz * cz) ** 0.5 + r
        else:
            reach = _travel_reach(p, (cx, cy, cz)) + r
        if reach > r_unscaled:
            r_unscaled = reach
    try:
        return r_unscaled * float(ship.GetScale())
    except Exception:
        return r_unscaled
