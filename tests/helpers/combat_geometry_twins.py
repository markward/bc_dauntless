"""Python references of the combat geometry (moved out of
engine/appc/combat.py in hygiene Task 5, unchanged): `sphere_hit` (K3M A8,
native/src/combat/src/projectile_geometry.cc sphere_hit) and
`bubble_bound_radius` (K3M B1, projectile_geometry.cc bubble_bound_radius),
slice 5L-3; `shield_bubble_entry` (the shield ellipsoid entry K2 and K3
compute in C, _dauntless_host.combat_test_shield_bubble_entry), slice 5L-4.
No engine code calls them; the tests hold the C answers against them. Each
reads combat's helpers at the call, so a test's patch of them still lands.
"""
from engine.appc import combat
from engine.appc.math import TGPoint3


def sphere_hit(point, center, radius: float) -> bool:
    """Point-in-sphere test using squared distance (no sqrt)."""
    dx = point.x - center.x
    dy = point.y - center.y
    dz = point.z - center.z
    r = float(radius)
    return (dx * dx + dy * dy + dz * dz) <= r * r


def bubble_bound_radius(ship) -> float:
    """A radius around ``ship.GetWorldLocation()`` that CONTAINS both the hull
    bounding sphere and the whole shield ellipsoid.

    This is a broadphase bound, not geometry: it exists so a caller can reject
    a candidate pair with one distance test instead of running the ellipsoid
    intersection. It must never under-estimate, or a shot that would have hit
    gets silently dropped — so it takes the ellipsoid centre offset into
    account rather than assuming the bubble is centred on the ship origin (on
    real hulls it is not: a Sovereign's model origin is -6.98 NIF units off in
    Z, and the box is stored as NIF x BC_MODEL_SCALE (0.01), so 0.0698 GU --
    about 12 m. The centre term still earns its place: a Keldon's -81 NIF Y is
    0.81 GU against a bound of roughly 4 GU.)

    bubble ⊆ sphere(ship_pos, |centre| + max(semi-axis)), and the semi-axes are
    the hull half-extents × SHIELD_ELLIPSOID_AXIS_SCALE. Without a cached box
    (headless, not yet realized, test fakes) it falls back to a bound derived
    from GetRadius(), which is conservative for the same reason: the AABB
    half-extents are bounded by the bounding-sphere radius.
    """
    try:
        # Scaled (world_radius = GetRadius(), base x scale): it must contain
        # the projectile loop's hull-sphere test, which uses the scaled radius.
        from engine.appc.collisions import world_radius
        radius = world_radius(ship)
    except Exception:
        # INFINITY, not 0.0. This bound is only ever used to REJECT a pair, so
        # the safe failure direction is "never reject". A 0.0 fallback culls
        # this ship against every projectile in the scene, silently, without
        # the narrow test ever being asked -- the exact under-estimate this
        # function's contract forbids. Infinity degrades to the pre-broadphase
        # behaviour (every pair goes to the narrow test) for that one ship.
        radius = float("inf")

    box = combat._hull_box_for(ship)
    if box is None:
        # No box => shield_bubble_entry returns None and only the hull sphere
        # test can fire, but bound for the bubble anyway so that a box
        # appearing later (realize order) cannot outgrow a cached bound.
        return radius * (1.0 + combat.SHIELD_ELLIPSOID_AXIS_SCALE)

    (cx, cy, cz), (hx, hy, hz) = box
    centre_len = (cx * cx + cy * cy + cz * cz) ** 0.5
    max_semi = max(abs(hx), abs(hy), abs(hz)) * combat.SHIELD_ELLIPSOID_AXIS_SCALE
    return max(radius, centre_len + max_semi)


def shield_bubble_entry(ship, ray_origin, ray_direction, max_dist: float):
    """World-space point where the segment enters ``ship``'s shield bubble, or
    ``None``.

    Mirrors ``ShipClass::TestHit`` (stbc_reference
    ``spec/ShieldFacingDamage.md`` §2.3 steps 4-6): take the segment into the
    ship's body frame, subtract the ellipsoid centre offset, divide
    component-wise by the semi-axes — which maps the ellipsoid onto the unit
    sphere — and intersect there. The near intersection is rescaled by the
    semi-axes and rotated back out to world space.

    ``None`` means "no bubble to stop this shot", and every caller degrades to
    the hull path on it. Four ways to get it, all deliberate:

    * the ship has no cached hull box (headless, not yet realized, test fakes);
    * the segment misses the ellipsoid entirely;
    * the segment is too short to reach it;
    * the origin is already INSIDE the bubble — BC runs the hull test first in
      that case (§2.3 step 5), and a point-blank shooter inside the bubble has
      no entry point to report.

    Does NOT consider shield charge. Callers that need "would a facing actually
    stop this" pair it with ``combat.shields_block``.
    """
    if ray_direction is None:
        return None
    box = combat._hull_box_for(ship)
    if box is None:
        return None
    (cx, cy, cz), (hx, hy, hz) = box
    ax = hx * combat.SHIELD_ELLIPSOID_AXIS_SCALE
    ay = hy * combat.SHIELD_ELLIPSOID_AXIS_SCALE
    az = hz * combat.SHIELD_ELLIPSOID_AXIS_SCALE

    # Body frame, relative to the ellipsoid centre, then onto the unit sphere.
    ox, oy, oz = combat._body_frame_delta(ship, ray_origin)
    o = ((ox - cx) / ax, (oy - cy) / ay, (oz - cz) / az)

    # The direction transforms the same way, but the component-wise divide is
    # anisotropic so it does not stay unit length. Renormalise, and carry the
    # shrink factor into max_dist so the segment's reach is preserved.
    if hasattr(ship, "GetWorldRotation"):
        R = ship.GetWorldRotation()
        col = (R.GetCol(0), R.GetCol(1), R.GetCol(2))
        db = tuple(ray_direction.x * c.x + ray_direction.y * c.y
                   + ray_direction.z * c.z for c in col)
    else:
        db = (ray_direction.x, ray_direction.y, ray_direction.z)
    d = (db[0] / ax, db[1] / ay, db[2] / az)
    d_len = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) ** 0.5
    if d_len < 1e-12:
        return None
    d = (d[0] / d_len, d[1] / d_len, d[2] / d_len)

    # Unit sphere at the origin.
    b = o[0] * d[0] + o[1] * d[1] + o[2] * d[2]
    c = o[0] * o[0] + o[1] * o[1] + o[2] * o[2] - 1.0
    if c <= 0.0:
        return None                      # origin inside the bubble
    if b >= 0.0:
        return None                      # pointing away
    disc = b * b - c
    if disc < 0.0:
        return None                      # misses
    t = -b - disc ** 0.5
    if t < 0.0 or t > float(max_dist) * d_len:
        return None                      # behind, or beyond the segment

    # Back out: unit sphere -> ellipsoid -> body -> world.
    px = (o[0] + d[0] * t) * ax + cx
    py = (o[1] + d[1] * t) * ay + cy
    pz = (o[2] + d[2] * t) * az + cz
    p = TGPoint3(px, py, pz)
    if hasattr(ship, "GetWorldRotation"):
        p.MultMatrixLeft(ship.GetWorldRotation())
    ship_pos = ship.GetWorldLocation()
    p.x += ship_pos.x
    p.y += ship_pos.y
    p.z += ship_pos.z
    return p
