"""Torpedo motion: position += velocity*dt, age increments, TTL expires.
Homing: when target_ship is set and age < guidance_lifetime, velocity
turns toward the target up to max_angular_accel × dt.
Collision: sphere_hit against any ship except source; first hit wins.
"""
from tests.helpers import sub_members as _sm
import pytest

from tests.helpers.one_set import InSet, one_set_for, share_one_set
from tests.helpers.art_ship import art_ship
from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.projectiles import Torpedo, register, _active
from tests.helpers.oracle_k3 import _guide, update_all
from engine.appc.subsystems import ShipSubsystem
from tests.helpers import obj_members  # noqa: E402


class _RotShip(InSet):
    def __init__(self, loc, rot):
        self._loc, self._rot = loc, rot
    def GetWorldLocation(self): return self._loc
    def GetWorldRotation(self): return self._rot


def test_guide_homes_on_center_mass_ignoring_subsystem_lock():
    """Audited Torpedo::Guide always homes the target ship's hull centre —
    the fire-time subsystem aim offset is dead weight in flight (BC never
    re-reads it during guidance). A subsystem attached to the ship must NOT
    pull the steer toward its own position."""
    R = TGMatrix3(); R.MakeIdentity()
    ship = _RotShip(TGPoint3(0.0, 0.0, 0.0), R)
    sub = ShipSubsystem("Port Nacelle")
    _sm.put(sub, _position=TGPoint3(0.0, 50.0, 0.0))   # +50 in ship local Y
    sub.SetParentShip(ship)

    t = Torpedo()
    # Position chosen so the bearing to the hull centre (0,0,0) and the
    # bearing to the subsystem (0,50,0) diverge.
    t.SetTranslateXYZ(100.0, -50.0, 0.0)
    obj_members.put(t, _velocity=TGPoint3(-10.0, 0.0, 0.0))
    _sm.put(t, _max_angular_accel=1000.0)              # ample turn authority
    _sm.put(t, _target_ship=ship)
    share_one_set(t, ship)                     # homing is same-set only

    _guide(t, dt=0.05)
    speed = _sm.get(t, '_velocity').Length()
    dir_y = _sm.get(t, '_velocity').y / speed
    # Bearing to hull centre from (100,-50,0): (-100,50,0) normalized -> y ~= 0.4472
    # Bearing to subsystem from (100,-50,0): (-100,100,0) normalized -> y ~= 0.7071
    assert dir_y == pytest.approx(0.4472, abs=1e-3)


@pytest.fixture(autouse=True)
def clear_registry():
    _active.clear()
    yield
    _active.clear()


def _torp_at(x, y, z, vx, vy, vz, ttl=30.0, age=0.0, src=None):
    t = Torpedo()
    t.SetTranslateXYZ(x, y, z)
    obj_members.put(t, _velocity=TGPoint3(vx, vy, vz))
    _sm.put(t, _ttl=ttl)
    _sm.put(t, _age=age)
    _sm.put(t, _source_ship=src)
    _sm.put(t, _damage=100.0)
    register(t)
    return t


class _FakeShip(InSet):
    def __init__(self, x, y, z, radius=10.0, dead=False):
        self._loc = TGPoint3(x, y, z)
        self._r = radius
        self._dead = dead
        self._hull = None
        _sm.put(self, _children=[])
        self._shields = None

    def GetWorldLocation(self): return self._loc
    def GetRadius(self): return self._r
    def IsDead(self): return 1 if self._dead else 0
    def GetHull(self): return self._hull
    def GetShields(self): return self._shields
    def GetNumChildSubsystems(self): return len(_sm.get(self, '_children'))
    def GetChildSubsystem(self, i): return _sm.get(self, '_children')[i]
    # combat damage attribution (reached via _advance_combat ->
    # pump) walks ship.GetSubsystems()/GetObjID(); mirror ShipClass.
    def GetSubsystems(self): return list(_sm.get(self, '_children'))
    def GetObjID(self): return id(self)


def test_torpedo_position_advances_by_velocity_dt():
    t = _torp_at(0, 0, 0, 10, 0, 0)
    update_all(dt=0.1, all_ships=[])
    assert t.GetTranslate().x == pytest.approx(1.0)
    assert _sm.get(t, '_age') == pytest.approx(0.1)


def test_torpedo_ttl_expires_removes_from_registry():
    _torp_at(0, 0, 0, 0, 0, 0, ttl=0.5, age=0.4)
    update_all(dt=0.2, all_ships=[])  # age becomes 0.6 > ttl
    assert _active == []


def test_torpedo_collides_with_ship_sphere():
    src = _FakeShip(-100, 0, 0)
    target = _FakeShip(5, 0, 0, radius=10.0)
    t = _torp_at(0, 0, 0, 10, 0, 0, src=src)
    hits = update_all(dt=0.1, all_ships=[src, target])
    # Position advances to (1,0,0); distance to (5,0,0) = 4 < radius 10 ⇒ hit
    assert len(hits) == 1
    assert hits[0][0] is t
    assert hits[0][1] is target
    # 4-tuple: (torpedo, ship, hit_point, hit_normal). Headless (no host) →
    # hit_point degrades to the torpedo's position and the normal is None
    # (no mesh trace).
    assert len(hits[0]) == 4
    t_pos = t.GetTranslate()
    assert hits[0][2].x == pytest.approx(t_pos.x)
    assert hits[0][2].y == pytest.approx(t_pos.y)
    assert hits[0][2].z == pytest.approx(t_pos.z)
    assert hits[0][3] is None
    assert _active == []


def test_torpedo_skips_source_ship():
    src = _FakeShip(0, 0, 0, radius=10.0)
    t = _torp_at(0, 0, 0, 1, 0, 0, src=src)
    update_all(dt=0.1, all_ships=[src])
    assert _active == [t]


def test_torpedo_skips_dead_ship():
    src = _FakeShip(-100, 0, 0)
    target = _FakeShip(5, 0, 0, radius=10.0, dead=True)
    _torp_at(0, 0, 0, 10, 0, 0, src=src)
    hits = update_all(dt=0.1, all_ships=[src, target])
    assert hits == []


def test_homing_torpedo_steers_toward_target():
    # Real ships: the guidance asks the C sensor query whether the FIRING
    # ship detects the target, and C answers for real objects only (a double
    # is never detected, so the torpedo would fly its last-seen cache: none).
    src = art_ship(loc=(-100.0, 0.0, 0.0), name="HomingSrc")
    target = art_ship(loc=(0.0, 100.0, 0.0), name="HomingTarget")
    share_one_set(src, target)                 # the torpedo joins at register
    t = _torp_at(0, 0, 0, 10, 0, 0, src=src)
    _sm.put(t, _target_ship=target)
    _sm.put(t, _guidance_lifetime=10.0)
    _sm.put(t, _max_angular_accel=1.0)
    update_all(dt=0.1, all_ships=[src, target])
    assert _sm.get(t, '_velocity').y > 0.5
    assert _sm.get(t, '_velocity').x < 10.0
    speed = (_sm.get(t, '_velocity').x**2 + _sm.get(t, '_velocity').y**2 + _sm.get(t, '_velocity').z**2) ** 0.5
    assert speed == pytest.approx(10.0, abs=0.01)


def test_dumbfire_velocity_unchanged():
    src = _FakeShip(-100, 0, 0)
    t = _torp_at(0, 0, 0, 10, 0, 0, src=src)
    _sm.put(t, _target_ship=None)
    update_all(dt=0.1, all_ships=[src])
    assert _sm.get(t, '_velocity').x == 10.0
    assert _sm.get(t, '_velocity').y == 0.0


def test_homing_past_guidance_lifetime_stops_steering():
    # Real ships, so the firing ship DOES detect the target and only the
    # spent guidance lifetime keeps the torpedo straight (a double is never
    # detected: the test would pass for the wrong reason).
    src = art_ship(loc=(-100.0, 0.0, 0.0), name="SpentSrc")
    target = art_ship(loc=(0.0, 100.0, 0.0), name="SpentTarget")
    share_one_set(src, target)                 # the torpedo joins at register
    t = _torp_at(0, 0, 0, 10, 0, 0, age=5.0, src=src)
    _sm.put(t, _target_ship=target)
    _sm.put(t, _guidance_lifetime=3.0)
    _sm.put(t, _max_angular_accel=1.0)
    initial_vx = _sm.get(t, '_velocity').x
    update_all(dt=0.1, all_ships=[src, target])
    assert _sm.get(t, '_velocity').x == initial_vx


def test_torpedo_uses_host_ray_trace_mesh_when_supplied(monkeypatch):
    """When ship_instances is supplied, hit_point comes from the mesh trace
    (host_io.ray_trace_mesh), not the post-advance position."""
    from engine import host_io
    src = _FakeShip(-100, 0, 0)
    target = _FakeShip(5, 0, 0, radius=10.0)
    t = _torp_at(0, 0, 0, 10, 0, 0, src=src)

    monkeypatch.setattr(
        host_io, "ray_trace_mesh",
        lambda iid, origin, direction, max_dist: ((7.0, 7.0, 7.0), (0.0, 0.0, -1.0), 1.0))

    instance_sentinel = object()
    hits = update_all(
        dt=0.1, all_ships=[src, target],
        ship_instances={target: instance_sentinel},
    )
    assert len(hits) == 1
    _, ship, hit_point, hit_normal = hits[0]
    assert ship is target
    assert hit_point.x == pytest.approx(7.0)
    assert hit_point.y == pytest.approx(7.0)
    assert hit_point.z == pytest.approx(7.0)
    # Mesh trace also carries the surface normal through to the hit tuple.
    assert hit_normal.x == pytest.approx(0.0)
    assert hit_normal.y == pytest.approx(0.0)
    assert hit_normal.z == pytest.approx(-1.0)


@pytest.fixture(autouse=True)
def _doubles_share_one_set(monkeypatch):
    """A torpedo only meets ships in its own FRAME (engine.systems.frames);
    the doubles all stand in one set, and a torpedo joins its shooter's."""
    one_set_for(_FakeShip, monkeypatch=monkeypatch)
