"""Python references of K3's projectile geometry (moved out of
engine/appc/combat.py in hygiene Task 5, unchanged): `sphere_hit` (K3M A8,
native/src/combat/src/projectile_geometry.cc sphere_hit) and
`bubble_bound_radius` (K3M B1, projectile_geometry.cc bubble_bound_radius).
No engine code calls them; the tests hold the C answers against them.
"""
from engine.appc import combat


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
