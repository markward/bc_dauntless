"""The Python reference the C collision step was written from; test-only.

A FROZEN copy, verbatim, of the pair geometry the deleted Python collision
loop (engine/appc/collisions.py's ``resolve_collisions`` / ``_respond_pair``,
deleted by T20 slice 20-J, spec §10 ruling 23) used: the hull-piece narrow
phase, the hull contact, the rock-vs-shields pair and its contact. The C
twins (native/src/combat/src/collision_geometry.cc) are pinned against it by
tests/unit/test_native_collision_geometry.py; nothing in engine/ imports it.
Never edit a body here to follow a C change: a change to the twins that
moves an answer is a behaviour change (the collision vectors are the
contract, tests/unit/test_collision_vectors.py).

What the copies call that engine/ still has (the bodies the C snapshot,
scenery contacts and torpedo code keep) is imported from
engine.appc.collisions, unchanged.
"""
import math

from engine.appc.collisions import (  # noqa: F401 -- the copies' names
    COLLISION_RADIUS_SCALE, _BUBBLE_MISS, _Body, _NO_OFFSET, _bubble_contact,
    world_radius)
from engine.appc.math import TGPoint3
from engine.systems.frames import shifted as _shifted


def _deepest_piece_overlap(obj_a, obj_b, b_offset=_NO_OFFSET):
    """Narrow-phase the pair against their authored hull pieces.

    Returns:
      * ``None``  — at least one side has no pieces; caller keeps the broad
        phase. This is the fallback for planets, asteroids and anything whose
        model has not realized.
      * ``()``    — both sides have pieces and none of them overlap: NOT a
        collision, however much the model-wide bounds intersect. This is also
        what a cull that leaves one side empty means: pieces exist, none are
        in range.
      * ``(centre_a, radius_a, centre_b, radius_b)`` — the most deeply
        overlapping pair, i.e. the one whose surfaces interpenetrate furthest.
        Deepest rather than first so the contact normal describes the dominant
        contact when several pieces meet at once.

    `b_offset` puts B in A's set-local coordinates (see _shifted); every
    returned centre, B's included, is in A's frame.
    """
    from engine.appc.hull_bounds import has_hull_bounds, hull_spheres_near
    # "No pieces" and "no pieces NEAR" are different answers — the first falls
    # back to the broad phase, the second is a definitive miss — so the
    # has_hull_bounds check has to come before the cull, not be inferred from
    # an empty result.
    if not has_hull_bounds(obj_a) or not has_hull_bounds(obj_b):
        return None
    # Each side is culled against the other's model-wide bound before anything
    # is transformed into world space. world_radius (GetRadius(), already
    # scaled) is the scaled AABB corner distance, comfortably larger than any real
    # reach, so the cull cannot drop a pair the loop below would have found.
    # The pieces themselves are cached at GetScale() == 1 and hull_bounds
    # multiplies centre and radius by the live GetScale(), so they are
    # already in the same scaled space.
    # B's location into A's frame for A's cull; A's into B's for B's cull.
    pieces_a = hull_spheres_near(obj_a, _shifted(obj_b.GetWorldLocation(), b_offset),
                                 world_radius(obj_b))
    if not pieces_a:
        return ()
    pieces_b = hull_spheres_near(obj_b, _shifted(obj_a.GetWorldLocation(), b_offset, -1.0),
                                 world_radius(obj_a))
    if not pieces_b:
        return ()
    if b_offset != _NO_OFFSET:
        # B's pieces come back in B's frame; compare them in A's.
        pieces_b = [(_shifted(cb, b_offset), rb) for cb, rb in pieces_b]

    best = None
    best_pen = 0.0
    for ca, ra in pieces_a:
        for cb, rb in pieces_b:
            ddx = cb.x - ca.x
            ddy = cb.y - ca.y
            ddz = cb.z - ca.z
            d2 = ddx * ddx + ddy * ddy + ddz * ddz
            reach = (ra + rb) * COLLISION_RADIUS_SCALE
            if d2 >= reach * reach:
                continue
            pen = reach - math.sqrt(d2)
            if best is None or pen > best_pen:
                best_pen = pen
                best = (ca, ra, cb, rb)
    return best if best is not None else ()


def _shielded_against_rocks(obj) -> bool:
    """A non-rock ship whose shields would stop a rock right now."""
    from engine.appc.ships import ShipClass
    from engine.rocks.rock import is_rock
    from engine.appc.combat import shields_block
    return (isinstance(obj, ShipClass) and not is_rock(obj)
            and shields_block(obj))


def _shield_pair(a: "_Body", b: "_Body"):
    """(ship_body, rock_body, ship_is_a) for a rock meeting a shielded ship,
    else None. Rock<->rock, debris and planets never qualify."""
    from engine.rocks.rock import is_rock
    rock_a, rock_b = is_rock(a.obj), is_rock(b.obj)
    if rock_a == rock_b:
        return None
    ship, rock, ship_is_a = (b, a, False) if rock_a else (a, b, True)
    if not _shielded_against_rocks(ship.obj):
        return None
    return ship, rock, ship_is_a


def _hull_contact(a: "_Body", b: "_Body", b_offset=_NO_OFFSET):
    """The pair's hull contact (B already in A's frame), or None: normal
    (A -> B), penetration, the smaller contact radius (scuff size), each
    side's contact boundary point, and the hull-trace reach."""
    dx = b.center.x - a.center.x
    dy = b.center.y - a.center.y
    dz = b.center.z - a.center.z
    dist2 = dx * dx + dy * dy + dz * dz
    # Effective boundary is scaled below the raw bounding-sphere sum so hulls
    # visually close most of the gap before the hit registers (spec §4) --
    # per body: a rock's shrink is 1.0 (see _boundary_shrink).
    sum_r = a.contact + b.contact
    if dist2 >= sum_r * sum_r:
        return None
    dist = math.sqrt(dist2)
    if dist < 1e-9:
        return None  # concentric: degenerate normal, skip

    # NARROW PHASE. Everything above is a broad phase against one sphere round
    # each whole model, which for a BC hull is both generous (the AABB corner
    # distance) and unable to express concavity — a starbase's docking bay is a
    # void between structures. Responding on that alone made a ship that is
    # visibly clear of a station register a hit: hull ticking down while parked,
    # range readout at 0.00 km because the surface distance had gone negative.
    #
    # When BOTH sides carry authored per-shape bounds, re-run the test against
    # the pieces and take the deepest-overlapping pair as the real contact. One
    # side lacking them (planets, asteroids, anything unrealized) falls back to
    # the broad-phase answer: we cannot descend a hierarchy only one side has,
    # and failing open there would switch collisions off for most of the game.
    narrowed = _deepest_piece_overlap(a.obj, b.obj, b_offset)
    if narrowed is not None:
        if not narrowed:
            return None  # pieces exist on both sides and none of them touch
        pa, ra, pb, rb = narrowed
        ndx, ndy, ndz = pb.x - pa.x, pb.y - pa.y, pb.z - pa.z
        ndist = math.sqrt(ndx * ndx + ndy * ndy + ndz * ndz)
        if ndist < 1e-9:
            return None
        dist = ndist
        sum_r = ra + rb
        nx, ny, nz = ndx / ndist, ndy / ndist, ndz / ndist
        # Contact point: on the surface of A's overlapping piece, facing B.
        cx, cy, cz = pa.x + nx * ra, pa.y + ny * ra, pa.z + nz * ra
    else:
        nx, ny, nz = dx / dist, dy / dist, dz / dist
        eff_ra = a.contact
        cx, cy, cz = (a.center.x + nx * eff_ra,
                      a.center.y + ny * eff_ra,
                      a.center.z + nz * eff_ra)

    # Scuff decal size from the contact geometry (visual only; see scuff_radius_gu).
    if narrowed:
        r_small = min(ra, rb)
    else:
        r_small = min(a.contact, b.contact)
    pen = sum_r - dist
    # Each ship's contact BOUNDARY point (its piece surface facing the other):
    # a's is the contact itself; b's sits `pen` back along the normal. These
    # are what the hull traces start from and fall back to (_trace_own_hull).
    # Deliberately NOT the whole-body sphere surface, which after the piece
    # narrow phase can sit ~1 GU off the hull.
    boundary_a = TGPoint3(cx, cy, cz)
    boundary_b = TGPoint3(cx - nx * pen, cy - ny * pen, cz - nz * pen)
    return (nx, ny, nz), pen, r_small, boundary_a, boundary_b, 2.0 * sum_r


def _shield_contact(a: "_Body", b: "_Body"):
    """Rock vs a shielded ship's bubble. Returns:

      * None -- not a rock meeting raised shields: the plain hull contact,
        both sides bypassing shields (ramming).
      * _BUBBLE_MISS -- shields up, rock not touching the bubble: no contact.
      * a bool (ship_is_a) -- shields up but no bubble to meet (see below):
        the hull contact, with the ship's side cascading through shields.
      * a tuple -- the bubble contact, same shape as _hull_contact plus the
        bubble point and ship_is_a."""
    pair = _shield_pair(a, b)
    if pair is None:
        return None
    ship, rock, ship_is_a = pair
    hit = _bubble_contact(ship, rock)
    if hit is _BUBBLE_MISS:
        return hit
    if hit is None:
        # Shields up but no bubble to meet: no cached hull box, or the rock
        # is already inside the bubble. The hull is the contact; the ship's
        # share still cascades through its shields, as a weapon's does.
        return ship_is_a
    point, (snx, sny, snz), pen = hit
    s = 1.0 if ship_is_a else -1.0
    nx, ny, nz = s * snx, s * sny, s * snz          # A -> B
    # The ship's boundary is the bubble point; the rock's surface sits `pen`
    # back along the ship -> rock normal (same relation as the hull case:
    # boundary_b = boundary_a - n_ab * pen).
    rock_pt = TGPoint3(point.x - snx * pen, point.y - sny * pen,
                       point.z - snz * pen)
    boundary_a, boundary_b = (point, rock_pt) if ship_is_a else (rock_pt, point)
    from engine.appc.combat import bubble_bound_radius
    reach = 2.0 * (bubble_bound_radius(ship.obj) + rock.contact)
    return ((nx, ny, nz), pen, rock.contact, boundary_a, boundary_b, reach,
            point, ship_is_a)
