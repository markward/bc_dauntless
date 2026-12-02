"""Collision pieces know which articulated part they sit on.

A severed Bird of Prey wing is hidden by the renderer (a zero node override
collapses its subtree) but the SIM had no way to know, so the wing kept
colliding and kept absorbing narrow-phase hits from empty space.
"""
import pytest

from engine.appc import hull_bounds as hb
from tests.helpers import hull_bounds_twins as twin
from engine.appc import part_severance as ps
from tests.helpers.articulation_stage import rig_store  # noqa: F401
from tests.helpers import art_members
from tests.helpers.art_ship import ArtShip


class _Ship(ArtShip):
    """Minimal stand-in: hull_bounds only reads __dict__, the leaf and the
    world transform. A real ShipClass satisfies all three. Identity world
    transform, so body frame == world frame and a test can assert on
    hull_spheres_world without unwinding a rotation."""

    def __init__(self):
        super().__init__()
        art_members.set_leaf(self, "birdofprey")
        art_members.put(self, poses={})

    def GetWorldLocation(self):
        from engine.appc.math import TGPoint3
        return TGPoint3(0.0, 0.0, 0.0)

    def GetWorldRotation(self):
        from engine.appc.math import TGMatrix3
        return TGMatrix3()

    def GetScale(self):
        return 1.0


def _nif(spheres):
    """Undo cache_hull_bound_spheres' NIF->ship factor, so a test can state
    the sphere it wants in SHIP units and have it survive the round trip."""
    from engine.host_loop import BC_MODEL_SCALE
    inv = 1.0 / BC_MODEL_SCALE
    return [(cx * inv, cy * inv, cz * inv, r * inv) for cx, cy, cz, r in spheres]


def _pose(ship, deflection):
    """Set `ship`'s per-part poses `deflection` of the way (0..1) along each
    part's swing from the NIF pose to its authored "cruise" pose -- the
    fully-deflected (up/cold) pose at 1.0 -- what
    `articulation.part_transform_point` (via `pose_for_part`) reads."""
    from engine.appc import articulation, part_pose
    art_members.put(ship, poses={
        p.GetName(): part_pose.interpolate(
            part_pose.IDENTITY, p.pose_for("cruise"), p.anchor, deflection)
        for p in articulation.rig_for("birdofprey")
    })


# A point deep inside the derived box for "birdofprey"'s "left wing" and
# inside no other box, so part_for_point attributes it outright rather than
# to None.
WING_PT = (-0.80, -0.20, -0.30)
# Deep inside the "birdofprey" body box ONLY -- unambiguous, not an overlap
# case. This is the brief's original literal value.
#
# UPDATED REASONING (fix round 2, restores the brief's original literal after
# a round-1 deviation). Round 1 found that this point is NOT in the
# wing/body overlap band the brief's comment describes: part_for_point
# resolves it outright to the concrete name "birdofprey" (the body box's own
# name), not None -- confirmed by tests/unit/test_part_severance.py's own
# comment for the equivalent x=0.0 case ("inside the BODY box only (not
# ambiguous)"). Round 1 worked around that by moving BODY_PT into the
# overlap band (x=0.20), which does raw-resolve to None, but that only
# exercises part_for_point's pre-existing ambiguity rule -- it would pass
# even without the movable-part narrowing below and so proves nothing about
# it.
#
# Round 2 adds that narrowing: cache_hull_bound_spheres now tags a piece
# with a part name ONLY if that part can actually move or detach (union of
# articulation.rig_for's nodes and articulation.detachable_for's keys) --
# "birdofprey" (the body) is neither, so a piece here is untagged (None) at
# the CACHE level even though part_for_point itself resolves it to a
# concrete name. Restoring the original literal makes this point do exactly
# what it is meant to: a representative, unambiguous BODY point that proves
# the narrowing, not the overlap rule, is what untags it. See
# test_a_boxed_but_INERT_part_is_not_tagged for the same idea pinned
# explicitly against "head".
BODY_PT = (0.0, -0.20, 0.05)
# Deep inside the derived box for "birdofprey"'s "head" and inside no other box.
# "head" is boxed (part_for_point resolves it) but neither rigged
# (articulation.rig_for has no "head" Part) nor detachable
# (articulation.detachable_for has no "head" key) -- the exact case the
# movable-part narrowing in cache_hull_bound_spheres exists for.
HEAD_PT = (0.0, 0.5, 0.0)


def test_the_fixture_points_attribute_as_this_file_assumes():
    """Guards every other test in this file. If the derived per-part boxes
    this file's conftest fixture seeds are ever re-authored, these constants
    stop meaning what the tests below need them to mean, and those tests
    would pass vacuously instead of failing here.

    WING_PT resolves to a MOVABLE part outright. BODY_PT and HEAD_PT both
    resolve to concrete, unambiguous part names -- NOT None -- because
    part_for_point knows nothing about movability; it is
    cache_hull_bound_spheres' movable-part narrowing (not part_for_point)
    that turns "birdofprey" and "head" into None downstream. Asserting the
    raw resolution here, rather than `is None`, is what makes this guard
    actually pin something: an `is None` assertion on either would pass
    whether or not the movable-part narrowing below existed."""
    assert ps.part_for_point("birdofprey", WING_PT) == "left wing"
    assert ps.part_for_point("birdofprey", BODY_PT) == "birdofprey"
    assert ps.part_for_point("birdofprey", HEAD_PT) == "head"


def test_a_wing_piece_is_tagged_with_its_part():
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05)]))
    (_c, _r, part), = ship.__dict__["_hull_bound_spheres"]
    assert part == "left wing"


def test_a_body_piece_is_tagged_None():
    """Unattributed is the safe answer and must stay the common one: a piece
    with no part behaves exactly as it did before this change.

    BODY_PT resolves via part_for_point to the concrete name "birdofprey"
    (see the guard test above) -- it is the movable-part narrowing in
    cache_hull_bound_spheres, not part_for_point's ambiguity rule, that
    untags it here, because the body can neither move nor detach."""
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*BODY_PT, 0.05)]))
    (_c, _r, part), = ship.__dict__["_hull_bound_spheres"]
    assert part is None


def test_a_boxed_but_INERT_part_is_not_tagged():
    """A part can be boxed (part_for_point resolves it) without being
    rigged or detachable -- "head" is exactly that case. Tagging it would
    put a piece on the part-transform path (a later task) and the detach
    check for no reason it could ever act on, since the head can neither
    move nor come off. This is the case the movable-part narrowing in
    cache_hull_bound_spheres exists for."""
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*HEAD_PT, 0.05)]))
    (_c, _r, part), = ship.__dict__["_hull_bound_spheres"]
    assert part is None


def test_a_severed_parts_pieces_leave_hull_spheres_world(monkeypatch):
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05), (*BODY_PT, 0.05)]))
    assert len(twin.hull_spheres_world(ship)) == 2
    monkeypatch.setattr(ps, "is_detached", lambda s, name: name == "left wing")
    assert len(twin.hull_spheres_world(ship)) == 1, (
        "the severed wing's piece must stop colliding")


def test_a_severed_parts_pieces_leave_hull_spheres_near(monkeypatch):
    """hull_spheres_near is the one the collisions.py fallback
    actually calls, and it has its own body-frame fast path — so it needs its
    own assertion, not the world variant's."""
    from engine.appc.math import TGPoint3
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05), (*BODY_PT, 0.05)]))
    here = TGPoint3(0.0, 0.0, 0.0)
    assert len(twin.hull_spheres_near(ship, here, 10.0)) == 2
    monkeypatch.setattr(ps, "is_detached", lambda s, name: name == "left wing")
    assert len(twin.hull_spheres_near(ship, here, 10.0)) == 1


def test_bound_radius_still_counts_a_severed_part(monkeypatch):
    """DELIBERATE. bound_radius is a gate that must ENCLOSE the pieces before
    a caller expands into them; over-stating it is safe, under-stating it
    lets a ship fly through geometry. Left conservative on purpose — do not
    "fix" this."""
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05)]))
    before = twin.bound_radius(ship)
    assert before > 0.0
    monkeypatch.setattr(ps, "is_detached", lambda s, name: True)
    assert twin.bound_radius(ship) == pytest.approx(before)


def test_an_unrigged_ship_tags_nothing():
    """The overwhelming majority of hulls. A ship with no rig must take
    exactly the path it took before parts existed."""
    ship = _Ship()
    art_members.set_leaf(ship, "")
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05)]))
    (_c, _r, part), = ship.__dict__["_hull_bound_spheres"]
    assert part is None


# ── Mid-travel ───────────────────────────────────────────────────────────────

def test_a_wing_piece_moves_with_its_part_at_full_deflection():
    """The piece must sit where the wing is DRAWN. `part_transform_point` is
    the same pose the renderer's node matrix is built from, so the
    collision sphere and the drawn mesh agree by construction."""
    from engine.appc import articulation
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05)]))

    _pose(ship, 0.0)
    (rest, _r) = twin.hull_spheres_world(ship)[0]

    _pose(ship, 1.0)
    (moved, _r2) = twin.hull_spheres_world(ship)[0]

    expected = articulation.part_transform_point(ship, WING_PT)
    assert (moved.x, moved.y, moved.z) != (rest.x, rest.y, rest.z)
    assert moved.x == pytest.approx(expected[0], abs=1e-6)
    assert moved.y == pytest.approx(expected[1], abs=1e-6)
    assert moved.z == pytest.approx(expected[2], abs=1e-6)


def test_an_untagged_piece_never_moves():
    """The common case, and the one that must stay byte-identical: a piece on
    no part is unaffected at any deflection."""
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*BODY_PT, 0.05)]))
    _pose(ship, 0.0)
    (rest, _r) = twin.hull_spheres_world(ship)[0]
    _pose(ship, 1.0)
    (same, _r2) = twin.hull_spheres_world(ship)[0]
    assert (same.x, same.y, same.z) == (rest.x, rest.y, rest.z)


def test_hull_spheres_near_ACCEPTS_a_piece_at_its_MOVED_position():
    """The half a weak test would miss. hull_spheres_near rejects in the
    ship's BODY frame before transforming out, so if the part transform were
    applied only to survivors, a moved piece would be rejected against its
    REST position and never returned at all."""
    from engine.appc import articulation
    from engine.appc.math import TGPoint3
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05)]))
    _pose(ship, 1.0)
    mx, my, mz = articulation.part_transform_point(ship, WING_PT)

    # A tight query centred on where the wing IS, too small to reach its rest
    # position. At identity world transform, body frame == world frame.
    got = twin.hull_spheres_near(ship, TGPoint3(mx, my, mz), 0.01)
    assert len(got) == 1, "a moved piece must be found where it is drawn"

    rest_only = twin.hull_spheres_near(ship, TGPoint3(*WING_PT), 0.01)
    assert rest_only == [], (
        "the piece's REST position must be empty once the wing has moved")


# ── bound_radius must enclose a piece across its whole TRAVEL ───────────────
#
# A point deep inside the "left wing" box (and no other) chosen so that the
# largest |centre| over the wing's 0->1 travel occurs in the MIDDLE of the
# arc, not at either end: reach 0.6878 at rest, 0.6876 fully deflected, but
# 0.6969 at deflection ~0.497. Derived, not guessed -- the hinge is
# (-0.16, 0, 0.05) about +Y, so the piece sweeps a circle whose far point is
# where its offset from the hinge lines up with the hinge's own offset from
# the ship origin; this point is placed ~22 degrees of the 45-degree travel
# short of that alignment. It exists to falsify a "max of the two endpoints"
# bound, which understates it by 1.3%.
WING_MID_TRAVEL_PT = (-0.65810, -0.20, 0.00642)

# Radius used by the travel tests. Stated once: the assertions compare a
# derived reach against bound_radius, and both carry this term.
_PIECE_R = 0.05


def _reach(centre, r=_PIECE_R):
    """|centre| + r -- the same quantity bound_radius maximises."""
    return (centre[0] ** 2 + centre[1] ** 2 + centre[2] ** 2) ** 0.5 + r


def test_the_mid_travel_fixture_point_attributes_as_this_file_assumes():
    """Same role as the guard at the top of this file. If the derived boxes
    move, WING_MID_TRAVEL_PT stops being on the wing and the two tests below
    would pass vacuously against an untagged piece."""
    assert ps.part_for_point("birdofprey", WING_MID_TRAVEL_PT) == "left wing"


def test_bound_radius_encloses_a_wing_piece_at_FULL_deflection():
    """THE REGRESSION. bound_radius took max(|centre| + r) over REST
    centres, but a tagged piece MOVES -- so once the wings deflect, a piece
    can reach outside the very radius that gates it, and a pair whose wings
    really do touch is gated out of collision entirely."""
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, _PIECE_R)]))
    _pose(ship, 1.0)
    (moved, r) = twin.hull_spheres_world(ship)[0]
    moved_reach = _reach((moved.x, moved.y, moved.z), r)
    assert twin.bound_radius(ship) >= moved_reach - 1e-9, (
        "the gate must still enclose the wing once it has deflected")


def test_bound_radius_encloses_a_wing_piece_at_EVERY_point_of_its_travel():
    """Endpoints are not enough. A piece sweeps an arc, and the far point of
    that arc can fall in the MIDDLE of the travel -- see
    WING_MID_TRAVEL_PT's derivation. The oracle here is a fine sweep of the
    real transform, deliberately not a second copy of the formula under
    test."""
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_MID_TRAVEL_PT, _PIECE_R)]))
    gate = twin.bound_radius(ship)
    worst = 0.0
    for step in range(201):
        _pose(ship, step / 200.0)
        (c, r) = twin.hull_spheres_world(ship)[0]
        worst = max(worst, _reach((c.x, c.y, c.z), r))
    assert worst > _reach(WING_MID_TRAVEL_PT) + 1e-4, (
        "fixture check: this point's arc must peak mid-travel, above rest")
    assert gate >= worst - 1e-9, (
        "the gate must enclose the piece everywhere in its travel, not just "
        "at the two ends")


def test_bound_radius_encloses_a_piece_through_INTERRUPTED_transitions(
        rig_store):
    """A transition can be interrupted at any point and restarted from where
    the part is (spec 2026-09-25 §4.1), so the reachable set is not one arc
    between two authored poses. Drive the real articulation step (the
    native one, Stage 3e Task 11; on a registered Bird of Prey at the
    identity transform, its state forced by the dev override) through a
    run of mid-swing state flips and check the gate encloses every
    position the piece is actually drawn at."""
    from engine.appc import articulation
    from tests.helpers.articulation_stage import (
        rigged_ship, step_articulation)
    ship = rigged_ship("birdofprey")
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_MID_TRAVEL_PT, _PIECE_R),
                                            (*WING_PT, _PIECE_R)]))
    gate = twin.bound_radius(ship)
    worst = 0.0
    plan = ["cruise"] * 13 + ["red"] * 7 + ["warp"] * 5 + ["red"] * 11 + \
        ["cruise"] * 30 + ["red"] * 3 + ["yellow"] * 40
    for s in plan:
        articulation.set_dev_override(s)
        step_articulation(ship, 1.0 / 15.0)
        for c, r in twin.hull_spheres_world(ship):
            worst = max(worst, _reach((c.x, c.y, c.z), r))
    assert worst > _reach(WING_PT) + 1e-4 or worst > _reach(
        WING_MID_TRAVEL_PT) + 1e-4, "fixture check: the pieces must move"
    assert gate >= worst - 1e-9


def test_bound_radius_for_an_UNTAGGED_piece_is_the_old_arithmetic():
    """The overwhelming majority of pieces, and every piece on an unrigged
    hull. Travel awareness must not perturb them by so much as a float."""
    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*BODY_PT, _PIECE_R)]))
    assert twin.bound_radius(ship) == _reach(BODY_PT)


# ── The tag the caller already holds ─────────────────────────────────────────
# Every cached piece carries its part tag, decided once at cache time. The
# world/near sweeps then handed the bare POINT to `part_transform_point`,
# which re-derived that same tag with a full sorted distance scan over every
# box on the hull -- per piece, per sweep, per frame, for an answer already in
# the tuple being iterated.

def test_part_transform_point_uses_the_part_it_is_GIVEN():
    """Not the one it would attribute. Pinned with a point that attributes to
    NOTHING, so a re-derivation would return it unmoved."""
    from engine.appc import articulation
    from engine.appc import part_severance as _ps
    ship = _Ship()
    _pose(ship, 1.0)
    assert _ps.part_for_point("birdofprey", BODY_PT) not in ("left wing",), (
        "fixture check: this point must not attribute to the wing on its own")

    wing = next(p for p in articulation.rig_for("birdofprey")
                if p.GetName() == "left wing")
    from engine.appc import part_pose
    expected = part_pose.apply(articulation.pose_for_part(ship, wing), BODY_PT)

    assert articulation.part_transform_point(
        ship, BODY_PT, part="left wing") == expected
    # ...and with no tag supplied it still attributes for itself, unchanged.
    assert articulation.part_transform_point(ship, BODY_PT) == BODY_PT


def test_the_sweeps_do_not_RE_DERIVE_the_tag_they_already_hold(monkeypatch):
    """`hull_spheres_world` / `hull_spheres_near` carry the tag in the cached
    tuple. Exploding the attribution scan proves they pass it through rather
    than paying for it again."""
    from engine.appc import part_severance as _ps

    def _boom(*a, **k):
        raise AssertionError("part_for_point must not be called: the caller "
                             "already holds the tag")

    ship = _Ship()
    hb.cache_hull_bound_spheres(ship, _nif([(*WING_PT, 0.05)]))
    _pose(ship, 1.0)
    monkeypatch.setattr(_ps, "part_for_point", _boom)

    (moved, _r) = twin.hull_spheres_world(ship)[0]
    assert (moved.x, moved.y, moved.z) != WING_PT

    from engine.appc.math import TGPoint3
    near = twin.hull_spheres_near(ship, TGPoint3(moved.x, moved.y, moved.z), 0.1)
    assert len(near) == 1
