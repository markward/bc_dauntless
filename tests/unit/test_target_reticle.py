from tests.helpers import sub_members as _sm
import math
from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.subsystems import ShipSubsystem
from engine.ui.target_reticle import target_aim_point, build_target_reticle
from tests.helpers.art_ship import ArtShip, place


class _Sub(ShipSubsystem):
    pass


def _ship(loc, rot, radius=5.0):
    class _Ship(ArtShip):
        def __init__(self):
            super().__init__()
            self._t = None
            self._sub = None
            # The record holds what the getters answer (art_ship's rule).
            place(self, (loc.x, loc.y, loc.z), rot)
            self.SetRadius(float(radius))
        def GetWorldLocation(self): return loc
        def GetWorldRotation(self): return rot
        def GetRadius(self): return radius
        def GetTarget(self): return self._t
        def GetTargetSubsystem(self): return self._sub
    return _Ship()


def _identity():
    R = TGMatrix3(); R.MakeIdentity(); return R


def test_aim_point_no_target_is_none():
    p = _ship(TGPoint3(0, 0, 0), _identity())
    assert target_aim_point(p) is None


def test_aim_point_target_no_subsystem_is_hull_centre():
    tgt = _ship(TGPoint3(200, 0, 0), _identity())
    p = _ship(TGPoint3(0, 0, 0), _identity()); p._t = tgt
    a = target_aim_point(p)
    assert (abs(a.x - 200) < 1e-6 and abs(a.y) < 1e-6 and abs(a.z) < 1e-6)


def test_aim_point_subsystem_uses_rotated_world_pos():
    R = TGMatrix3(); R.MakeZRotation(math.pi / 2.0)
    tgt = _ship(TGPoint3(200, 0, 0), R)
    sub = _Sub("Port Nacelle"); _sm.put(sub, _position=TGPoint3(10, 0, 0))
    sub.SetParentShip(tgt)
    # The subsystem lock lives on the PLAYER (firing ship), not the target.
    p = _ship(TGPoint3(0, 0, 0), _identity()); p._t = tgt; p._sub = sub
    a = target_aim_point(p)
    # ship (200,0,0) + R·(10,0,0) = (200, 10, 0)
    assert abs(a.x - 200) < 1e-5 and abs(a.y - 10) < 1e-5 and abs(a.z) < 1e-5


def test_aim_point_destroyed_subsystem_falls_back_to_hull():
    tgt = _ship(TGPoint3(200, 0, 0), _identity())
    sub = _Sub("Port Nacelle"); _sm.put(sub, _position=TGPoint3(10, 0, 0))
    sub.SetParentShip(tgt); sub.SetDestroyed(True)
    p = _ship(TGPoint3(0, 0, 0), _identity()); p._t = tgt; p._sub = sub
    a = target_aim_point(p)
    assert abs(a.x - 200) < 1e-6 and abs(a.y) < 1e-6


def test_build_reticle_invisible_without_target():
    p = _ship(TGPoint3(0, 0, 0), _identity())
    r = build_target_reticle(p)
    assert r.visible is False


def test_build_reticle_box_only_when_no_subsystem():
    tgt = _ship(TGPoint3(200, 0, 0), _identity(), radius=7.0)
    p = _ship(TGPoint3(0, 0, 0), _identity()); p._t = tgt
    r = build_target_reticle(p)
    assert r.visible is True
    assert abs(r.ship_radius - 7.0) < 1e-6
    assert r.subtarget_pos is None


def test_build_reticle_ship_center_is_hull_not_subsystem():
    R = TGMatrix3(); R.MakeZRotation(math.pi / 2.0)
    tgt = _ship(TGPoint3(200, 0, 0), R, radius=6.0)
    sub = ShipSubsystem("Port Nacelle"); _sm.put(sub, _position=TGPoint3(10, 0, 0))
    sub.SetParentShip(tgt)
    p = _ship(TGPoint3(0, 0, 0), _identity()); p._t = tgt; p._sub = sub
    r = build_target_reticle(p)
    # ship_center stays at the hull centre…
    assert abs(r.ship_center[0] - 200) < 1e-6
    assert abs(r.ship_center[1] - 0) < 1e-6
    # …while the subtarget sits at the rotated subsystem mount (200,10,0).
    assert r.subtarget_pos is not None
    assert abs(r.subtarget_pos[0] - 200) < 1e-5
    assert abs(r.subtarget_pos[1] - 10) < 1e-5


def test_build_reticle_subtarget_agrees_with_aim_point():
    R = TGMatrix3(); R.MakeZRotation(math.pi / 2.0)
    tgt = _ship(TGPoint3(200, 0, 0), R)
    sub = _Sub("Port Nacelle"); _sm.put(sub, _position=TGPoint3(10, 0, 0))
    sub.SetParentShip(tgt)
    p = _ship(TGPoint3(0, 0, 0), _identity()); p._t = tgt; p._sub = sub
    r = build_target_reticle(p)
    a = target_aim_point(p)
    assert r.subtarget_pos is not None
    assert abs(r.subtarget_pos[0] - a.x) < 1e-9
    assert abs(r.subtarget_pos[1] - a.y) < 1e-9
    assert abs(r.subtarget_pos[2] - a.z) < 1e-9


def test_bar_alignment_fore_abeam_aft():
    from engine.appc.math import TGPoint3, TGMatrix3

    R = TGMatrix3(); R.MakeIdentity()   # player forward = +Y (GetCol(1))
    # Target dead ahead (+Y) -> alignment ~ +1.
    p = _ship(TGPoint3(0, 0, 0), R)
    tgt = _ship(TGPoint3(0, 100, 0), _identity()); p._t = tgt
    assert build_target_reticle(p).bar_alignment > 0.99
    # Target abeam (+X) -> alignment ~ 0.
    tgt2 = _ship(TGPoint3(100, 0, 0), _identity()); p._t = tgt2
    assert abs(build_target_reticle(p).bar_alignment) < 0.01
    # Target dead astern (-Y) -> alignment ~ -1.
    tgt3 = _ship(TGPoint3(0, -100, 0), _identity()); p._t = tgt3
    assert build_target_reticle(p).bar_alignment < -0.99


# --- pose_of + a locked subsystem (the TRACKING / CHASE camera's call) ------

def _locked(R=None):
    R = R if R is not None else _identity()
    tgt = _ship(TGPoint3(200, 0, 0), R)
    sub = _Sub("Port Nacelle"); _sm.put(sub, _position=TGPoint3(10, 2, 3))
    sub.SetParentShip(tgt)
    p = _ship(TGPoint3(0, 0, 0), _identity()); p._t = tgt; p._sub = sub
    return p, tgt


def test_aim_point_with_pose_of_and_a_locked_subsystem_is_the_live_answer():
    R = TGMatrix3(); R.MakeZRotation(0.7)
    p, tgt = _locked(R)
    live = target_aim_point(p)
    a = target_aim_point(
        p, pose_of=lambda o: (o.GetWorldLocation(), o.GetWorldRotation()))
    assert (a.x, a.y, a.z) == (live.x, live.y, live.z)


def test_aim_point_with_pose_of_follows_the_supplied_pose():
    p, tgt = _locked()
    R = TGMatrix3(); R.MakeZRotation(math.pi / 2.0)
    seen = []

    def pose_of(o):
        seen.append(o)
        return TGPoint3(300, 5, 0), R

    a = target_aim_point(p, pose_of=pose_of)
    assert seen == [tgt]
    # (300,5,0) + Rz(90)·(10,2,3) = (300-2, 5+10, 3)
    assert abs(a.x - 298) < 1e-5 and abs(a.y - 15) < 1e-5 and abs(a.z - 3) < 1e-5


def test_aim_point_with_pose_of_and_no_subsystem_is_the_supplied_centre():
    p, tgt = _locked()
    p._sub = None
    a = target_aim_point(p, pose_of=lambda o: (TGPoint3(300, 5, 0), _identity()))
    assert (a.x, a.y, a.z) == (300, 5, 0)


def test_aim_point_with_pose_of_follows_a_deflected_part_of_a_rigged_target():
    """The half of the pose_of path an unrigged ship cannot show: the mount
    is read from the REAL target through C, so a subsystem on an articulated
    part (a Bird of Prey's wing cannon, wings up) is aimed at where the part
    IS, placed with the supplied pose -- not at its rest mount."""
    from engine.appc import articulation, part_pose
    from engine.appc.articulation import part_transform_point
    from tests.helpers.art_ship import art_ship
    leaf, cannon = "birdofprey", (1.008, 0.450, -0.670)
    tgt = art_ship(leaf, poses={
        part.GetName(): part_pose.interpolate(
            part_pose.IDENTITY, part.pose_for("cruise"), part.anchor, 1.0)
        for part in articulation.rig_for(leaf)
    }, loc=(200.0, 0.0, 0.0))
    sub = _Sub("Star Cannon"); _sm.put(sub, _position=TGPoint3(*cannon))
    sub.SetParentShip(tgt)
    p = _ship(TGPoint3(0, 0, 0), _identity()); p._t = tgt; p._sub = sub
    R = TGMatrix3(); R.MakeZRotation(math.pi / 2.0)
    a = target_aim_point(p, pose_of=lambda o: (TGPoint3(300, 5, 0), R))

    def placed(body):
        v = TGPoint3(*body); v.MultMatrixLeft(R)
        return (300 + v.x, 5 + v.y, v.z)

    posed = placed(part_transform_point(tgt, cannon))
    rest = placed(cannon)
    assert math.dist(posed, rest) > 0.5          # the wing really is up
    assert math.dist((a.x, a.y, a.z), posed) < 1e-5
