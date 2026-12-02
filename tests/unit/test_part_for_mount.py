"""One rule for "which articulated part is this AUTHORED point on".

Hardpoint mounts (where a weapon is drawn and fires from), the subsystems a
severed part takes with it, and emitter + running lights all ask the same
question, so they all go through `part_severance.part_for_mount`. It asks the
model's own geometry (renderer::nearest_model_part: the part whose rest-pose
triangles are nearest) because box containment cannot answer it on the LC
Intrepid: the hull's box spans the nacelles, and a nacelle's box covers the
hull-mounted ventral aft phasers. Weapon-HIT attribution keeps the box rule.

C runtime phase 2 Task 16: the rule is C (native/src/host/
articulation_native.h THE ATTRIBUTION TABLE) and asks the renderer's model
directly, which no headless test has; the model's answers are seeded into
the table instead (tests/helpers/art_members.set_mount_part: what a
realized model would have answered, cached per leaf and rounded point).
"""
import _dauntless_host as _h
import pytest

from engine import host_loop
from engine.appc import articulated_part, articulation, part_pose, part_severance
from tests.helpers import art_members
from tests.helpers.art_ship import ArtShip

# Measured on LCintrepid.nif (ship units, node transforms applied).
_BOXES = {
    "hull": ((-0.663, -1.71, -0.326), (0.663, 1.71, 0.326)),
    "wing left": ((-0.724, -1.556, -0.217), (-0.331, -0.585, -0.0700)),
    "wing right": ((0.331, -1.556, -0.217), (0.724, -0.585, -0.0700)),
}
PORT_WARP = (-0.63, -1.1, -0.15)                # on the port nacelle
PORT_NACELLE_LIGHT = (-0.631987, -1.41707, -0.069732)   # on its dorsal skin
VENTRAL_AFT_PORT = (-0.383, -1.23692, -0.175237)       # hull-mounted phaser
_LEAF = "intrepidfixture"
_MODEL = 77


def _truth(point):
    """Stand-in for the native nearest-triangle query on this hull: the
    nacelles are outboard of |x| 0.5, the phaser strips are on the hull."""
    return "wing left" if point[0] < -0.5 else (
        "wing right" if point[0] > 0.5 else "hull")


def _rig():
    rig = []
    for name, x, angle in (("wing left", -0.323, 40.0), ("wing right", 0.323, -40.0)):
        p = articulated_part.ArticulatedPartProperty(name)
        anchor = (x, -1.2446, -0.1434)
        p.SetAnchor(*anchor)
        p.SetStatePose("warp", *part_pose.pose_to6(
            part_pose.hinge_pose(anchor, (0.0, 1.0, 0.0), angle)))
        rig.append(p)
    return tuple(rig)


_POINTS = (PORT_WARP, PORT_NACELLE_LIGHT, VENTRAL_AFT_PORT)


@pytest.fixture
def geometry(monkeypatch):
    """The fixture leaf's rig and boxes, and a model handle known for it
    (an unloaded one: no answer of its own)."""
    art_members.patch_rig(monkeypatch, _LEAF, _rig())
    art_members.patch_boxes(monkeypatch, _LEAF, _BOXES)
    art_members.patch_model(monkeypatch, _LEAF, _MODEL)


@pytest.fixture
def native(geometry):
    """...and the model's answers for the fixture's points, in the table."""
    for p in _POINTS:
        art_members.set_mount_part(_LEAF, p, _truth(p))


class _Sub:
    def __init__(self, name, pos):
        self.name, self._pos, self.condition = name, pos, 1.0

    def GetPosition(self):
        from engine.appc.math import TGPoint3
        p = TGPoint3()
        p.SetXYZ(*self._pos)
        return p

    def SetCondition(self, c):
        self.condition = c


class _Ship(ArtShip):
    """A real ship (its leaf is its record's member) that lists the test's
    subsystem doubles."""

    def __init__(self, subs=()):
        super().__init__()
        art_members.set_leaf(self, _LEAF)
        self._subs = list(subs)

    def _iter_subsystems(self):
        return iter(self._subs)


def _warp_pose():
    return _h.art_target_pose(articulation.rig_for(_LEAF)[0], "warp")


# ── the rule itself ──────────────────────────────────────────────────────────

def test_box_rule_gets_these_points_wrong():
    """Why this exists: the weapon-hit rule leaves the warp mount and the
    phaser unattributed and gives the nacelle light to the hull."""
    art_members.set_boxes(_LEAF, _BOXES)
    try:
        assert part_severance.part_for_point(_LEAF, PORT_WARP) is None
        assert part_severance.part_for_point(_LEAF, VENTRAL_AFT_PORT) is None
        assert part_severance.part_for_point(_LEAF, PORT_NACELLE_LIGHT) == "hull"
    finally:
        art_members.set_boxes(_LEAF, None)


def test_the_model_geometry_decides(native):
    assert part_severance.part_for_mount(_LEAF, PORT_WARP) == "wing left"
    assert part_severance.part_for_mount(_LEAF, PORT_NACELLE_LIGHT) == "wing left"
    assert part_severance.part_for_mount(_LEAF, VENTRAL_AFT_PORT) == "hull"


def test_answers_are_cached_per_leaf_and_point(native):
    """The table is keyed by the point rounded to 6 places."""
    for _ in range(3):
        assert part_severance.part_for_mount(
            _LEAF, (PORT_WARP[0] + 1e-9, PORT_WARP[1], PORT_WARP[2])) == \
            "wing left"
    assert {k for k in art_members.mount_parts() if k[0] == _LEAF} == {
        (_LEAF, tuple(round(v, 6) for v in p)) for p in _POINTS}


def test_without_a_loaded_model_it_falls_back_to_the_box_rule(geometry, monkeypatch):
    art_members.patch_model(monkeypatch, _LEAF, None)
    for p in _POINTS:
        assert part_severance.part_for_mount(_LEAF, p) == \
            part_severance.part_for_point(_LEAF, p)
    assert not [k for k in art_members.mount_parts() if k[0] == _LEAF]


def test_an_empty_native_answer_falls_back_and_is_not_cached(geometry):
    # The known model is not loaded: it answers "" -- the box rule, uncached.
    assert part_severance.part_for_mount(_LEAF, PORT_NACELLE_LIGHT) == "hull"
    assert part_severance.part_for_mount(_LEAF, PORT_NACELLE_LIGHT) == "hull"
    assert not [k for k in art_members.mount_parts() if k[0] == _LEAF]


def test_realizing_an_instance_records_the_leafs_model(monkeypatch):
    """A foreign id (no InstanceId) learns nothing; what a real instance
    learns, the model, is kept once (art_learn_leaf: realize's values)."""
    import _dauntless_host as _h
    art_members.patch_boxes(monkeypatch, _LEAF, _BOXES)
    art_members.patch_model(monkeypatch, _LEAF, None)
    articulation.part_boxes_for(_LEAF, iid=object())
    assert _h.art_leaf_model(_LEAF) is None
    _h.art_learn_leaf(_LEAF, model=55)
    _h.art_learn_leaf(_LEAF, model=56)          # kept once
    assert _h.art_leaf_model(_LEAF) == 55


# ── every consumer uses it ───────────────────────────────────────────────────

def test_a_nacelle_mount_follows_the_nacelle_and_a_hull_mount_stays(native):
    ship = _Ship()
    articulation.force_part_pose(ship, "wing left", _warp_pose())
    moved = articulation.part_transform_point(ship, PORT_WARP)
    assert moved == pytest.approx(part_pose.apply(_warp_pose(), PORT_WARP))
    assert articulation.part_transform_point(ship, VENTRAL_AFT_PORT) == VENTRAL_AFT_PORT


def test_a_severed_nacelle_takes_its_own_subsystems_not_the_hulls(native):
    warp = _Sub("Port Warp", PORT_WARP)
    phaser = _Sub("Ventral Aft Port", VENTRAL_AFT_PORT)
    ship = _Ship([warp, phaser])
    killed = part_severance._destroy_subsystems_on_part(ship, "wing left")
    assert killed == [warp]
    assert phaser.condition == 1.0


def test_lights_use_the_same_rule(native):
    ship = _Ship()
    articulation.force_part_pose(ship, "wing left", _warp_pose())
    assert host_loop._part_pose_at(ship, None, PORT_NACELLE_LIGHT) is not None
    assert host_loop._part_pose_at(ship, None, VENTRAL_AFT_PORT) is None


# ── Target offsets: only AUTHORED offsets use the mount rule ─────────────────
# A Manual Aim offset is a per-tick cursor pick, stored as the posed body
# point it hit and aimed at as that plain point (fire control native only,
# M5, R5): no part rule at all, so it never scans the model or grows
# `_mount_parts`. A subsystem lock's offset IS an authored mount, so it keeps
# the shared rule. (C's target_offset_world, weapon_geometry.cc, poses an
# offset only when it is a mount: these pin the two C pieces it is built
# from on the fixture's ship, part_severance.authored_mount_subsystem and
# articulation.part_transform_point, and its plain-point answer. The
# deleted Python transform until hygiene slice 2.9.)

class _Target(_Ship):
    """At the origin, identity rotation, scale 1, no hull: a real ship's
    own defaults."""


def _plain(target, point):
    """C's target offset for a point no mount claims: the plain body point
    (combat_test_target_offset_world with no mount)."""
    import _dauntless_host as _h
    from _dauntless_host import handle_of
    return tuple(_h.combat_test_target_offset_world(handle_of(target),
                                                    tuple(point)))


def test_a_manual_pick_on_a_folded_nacelle_aims_at_the_cursor(native):
    target = _Target([_Sub("Port Warp", PORT_WARP)])
    articulation.force_part_pose(target, "wing left", _warp_pose())
    # Drawn nacelle surface, at the warp pose: stored as it is, aimed at as
    # it is -- exactly the cursor's point.
    pick = part_pose.apply(_warp_pose(), (-0.6, -1.0, -0.15))
    assert part_severance.authored_mount_subsystem(target, pick) is None
    assert _plain(target, pick) == tuple(pick)


def test_manual_offsets_never_scan_the_model_or_grow_the_cache(native):
    target = _Target([_Sub("Port Warp", PORT_WARP)])
    articulation.force_part_pose(target, "wing left", _warp_pose())
    before = art_members.mount_parts()
    for i in range(50):
        p = (-0.6 + i * 0.001, -1.0, -0.15)
        assert part_severance.authored_mount_subsystem(target, p) is None
        _plain(target, p)
    assert art_members.mount_parts() == before


def test_a_subsystem_lock_offset_follows_its_part_by_the_mount_rule(native):
    target = _Target([_Sub("Port Warp", PORT_WARP)])
    articulation.force_part_pose(target, "wing left", _warp_pose())
    assert part_severance.authored_mount_subsystem(
        target, PORT_WARP) is target._subs[0]
    assert tuple(articulation.part_transform_point(target, PORT_WARP)) == \
        pytest.approx(part_pose.apply(_warp_pose(), PORT_WARP))


def test_a_target_without_subsystems_is_never_an_authored_mount():
    class _Planet:
        pass
    assert _h.severance_is_authored_mount(_Planet(), PORT_WARP) is False
