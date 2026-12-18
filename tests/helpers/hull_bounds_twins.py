"""Python readers of a ship's cached hull pieces (moved out of
engine/appc/hull_bounds.py in hygiene Task 5, unchanged).

Collision runs the C port (native/src/combat/src/collision_geometry.cc
hull_spheres_near) over the pieces engine/appc/hull_bounds.py caches and
pushes; no engine code reads them through Python any more. These are the
tests' reference: `hull_spheres_world` is the world-frame full set the tests
hold `hull_spheres_near`'s body-frame cull against. Twin-only: no test holds
`hull_spheres_near` here against the C port.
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
