"""Collision and hit radii follow GetScale().

GetBaseRadius() is the UNSCALED radius (SetRadius sets it; the host sets it
from the model at GetScale() == 1); GetRadius() is base x GetScale(), the
size every object DRAWS at. E1M2 scales its asteroids 3-8.5x, so a collision
radius of the raw base let the player fly most of the way into a rock
before contact (Mark, live). The collision broad phase, projectile sphere
hits and the death-splash reach all use the scaled GetRadius().

Rocks are also exempt from COLLISION_RADIUS_SCALE (0.8): that shrink
compensates for a SHIP hull sitting well inside its generous bounding sphere,
while a rock's sphere is its surface.

The contact tests run the PRODUCTION stage (tests/helpers/collision_stage;
T20 slice 20-J deleted the Python pair loop they drove).
"""
from tests.helpers import sub_members as _sm
import App
from engine.appc import collision_state
import pytest

from engine.appc import collisions
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from tests.helpers import collision_stage as stage
from tests.helpers import obj_members  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate():
    stage.forget_sets()
    yield
    stage.forget_sets()


def _rock(radius, scale, x=0.0, vx=0.0, name="R"):
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(radius, name=name, hull=1e9, mass=100.0)
    r.SetRadius(radius)            # exact, not quantised
    r.SetScale(scale)
    r.SetTranslateXYZ(x, 0.0, 0.0)
    r.SetVelocity(TGPoint3(vx, 0.0, 0.0))
    return r


def _ship(radius, x=0.0, vx=0.0, scale=1.0):
    s = ShipClass()
    s.SetRadius(radius)
    s.SetScale(scale)
    s.SetMass(1000.0)
    s.SetTranslateXYZ(x, 0.0, 0.0)
    s.SetVelocity(TGPoint3(vx, 0.0, 0.0))
    return s


def test_a_scaled_rocks_collision_body_is_scale_times_base():
    rock = _rock(1.2, 5.0)
    assert abs(collisions._resolve_body(rock).radius - 6.0) < 1e-9


def test_get_radius_is_scaled_and_effective_radius_scales_once():
    """Guard: GetRadius() is base x scale, and the helpers read the base, so
    nothing scales twice."""
    from engine.rocks.rock import effective_radius
    rock = _rock(1.2, 5.0)
    assert rock.GetRadius() == pytest.approx(6.0)
    assert rock.GetBaseRadius() == pytest.approx(1.2)
    assert effective_radius(rock) == pytest.approx(6.0)
    assert collisions._resolve_body(rock).radius == pytest.approx(
        rock.GetRadius())


def test_world_radius_is_get_radius_for_objects(monkeypatch):
    from engine.appc.objects import ObjectClass
    rock = _rock(1.2, 5.0)
    monkeypatch.setattr(ObjectClass, "GetRadius", lambda self: 42.0)
    assert collisions.world_radius(rock) == 42.0


@pytest.mark.parametrize("gap, collide", [(-1e-3, True), (1e-3, False)])
def test_two_rocks_collide_exactly_when_they_touch_visually(gap, collide):
    """Rock A draws at 1 x 3 = 3 GU, rock B at 2 x 2 = 4 GU: they touch at 7."""
    a = _rock(1.0, 3.0, x=0.0, vx=1.0, name="A")
    b = _rock(2.0, 2.0, x=7.0 + gap, vx=-1.0, name="B")
    hits = stage.collide(a, b)
    assert bool(hits) is collide


@pytest.mark.parametrize("gap, collide", [(-1e-3, True), (1e-3, False)])
def test_a_ship_keeps_the_boundary_shrink(gap, collide):
    """Two r=10 ships: boundary 0.8 x 20 = 16, unchanged."""
    a = _ship(10.0, x=0.0, vx=1.0)
    b = _ship(10.0, x=16.0 + gap, vx=-1.0)
    assert bool(stage.collide(a, b)) is collide


@pytest.mark.parametrize("gap, collide", [(-1e-3, True), (1e-3, False)])
def test_a_scaled_ship_shrinks_its_scaled_radius(gap, collide):
    """r=10 at scale 2 draws at 20: boundary with an r=10 ship is 0.8 x 30."""
    a = _ship(10.0, x=0.0, vx=1.0, scale=2.0)
    b = _ship(10.0, x=24.0 + gap, vx=-1.0)
    assert bool(stage.collide(a, b)) is collide


@pytest.mark.parametrize("gap, collide", [(-1e-3, True), (1e-3, False)])
def test_rock_ship_boundary_shrinks_only_the_ship(gap, collide):
    """Rock 1 x 5 = 5 (no shrink) + ship 0.8 x 10 = 8: contact at 13."""
    rock = _rock(1.0, 5.0, x=0.0, vx=1.0)
    ship = _ship(10.0, x=13.0 + gap, vx=-1.0)
    assert bool(stage.collide(rock, ship)) is collide


def test_a_scaled_rock_pair_meets_at_its_drawn_radius():
    """Two rocks drawn at 8 (radius 1 x scale 8) meet at 16: the scaled
    radius is the contact (the deleted Python broadphase's cell size, which
    an unscaled radius made too small, went with it: T20 slice 20-J)."""
    a = _rock(1.0, 8.0, x=0.0, vx=1.0, name="A")     # draws at 8
    b = _rock(1.0, 8.0, x=15.9, vx=-1.0, name="B")   # touching at 16
    assert stage.collide(a, b)


def test_torpedo_hits_a_scaled_rock_at_its_visible_surface():
    """A torpedo passing 4 GU from a rock of radius 1 drawn at scale 5 is
    inside the rock; the unscaled 1 GU sphere let it fly through."""
    from engine.appc import projectiles
    from engine.appc.projectiles import Torpedo, register
    from tests.helpers.k3_fight import step_hits
    projectiles._active.clear()
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "ScaleTorp")
    try:
        src = _ship(1.0, x=-100.0)
        pSet.AddObjectToSet(src, "Src")
        rock = _rock(1.0, 5.0, x=0.0)
        rock.SetTranslateXYZ(0.0, 4.0, 0.0)
        pSet.AddObjectToSet(rock, "ScaledRock")
        t = Torpedo()
        t.SetTranslateXYZ(-1.0, 0.0, 0.0)
        obj_members.put(t, _velocity=TGPoint3(10.0, 0.0, 0.0))
        _sm.put(t, _ttl=30.0)
        _sm.put(t, _source_ship=src)
        _sm.put(t, _damage=1.0)
        register(t)
        hits = step_hits(0.1, [src, rock])
        assert [(h[0], h[1]) for h in hits] == [(t, rock)]
    finally:
        projectiles._active.clear()
        App.g_kSetManager.DeleteSet("ScaleTorp")


def test_bubble_bound_covers_a_scaled_hull_sphere():
    from tests.helpers import combat_geometry_twins as geo_twins
    rock = _rock(1.0, 5.0)
    assert geo_twins.bubble_bound_radius(rock) >= 5.0


def test_splash_reach_uses_the_scaled_target_radius(monkeypatch):
    """A death splash of radius 2 centred 6 GU from a ship of radius 1 drawn
    at scale 5 overlaps its visible hull (5 + 2 > 6)."""
    from engine.appc import combat, splash_damage
    hits = []
    monkeypatch.setattr(combat, "apply_hit",
                        lambda target, dmg, *a, **k: hits.append((target, dmg)))
    from tests.helpers.one_set import share_one_set
    src = _ship(1.0, x=0.0)
    tgt = _ship(1.0, x=6.0, scale=5.0)
    share_one_set(src, tgt)
    pSet = src.GetContainingSet()
    App.g_kSetManager.AddSet(pSet, "ScaleSplash")
    try:
        pSet.AddObjectToSet(src, "Src")
        pSet.AddObjectToSet(tgt, "Tgt")
        src.SetSplashDamage(1000.0, 2.0)
        splash_damage.apply(src)
    finally:
        App.g_kSetManager.DeleteSet("ScaleSplash")
    assert [t for t, _ in hits] == [tgt]


def test_debris_chunk_radius_is_not_multiplied_by_its_render_scale():
    """A DebrisChunk's GetRadius() is already its world size in GU; its
    GetScale() is the RENDER scale of a shared model, not a size factor."""
    from engine.appc import debris_chunk
    from engine.appc.math import TGMatrix3

    class _Parent:
        pass
    # A chunk's numbers live in its native record (Stage 11+12 Task C2).
    parent = _Parent()
    c = debris_chunk.DebrisChunk(0, parent, 1, 1.0, 0.3, 57.0, None,
                                 TGPoint3(), TGMatrix3(), TGPoint3(), None,
                                 0x7C0FFFFF)
    assert (c.GetRadius(), c.GetScale()) == (0.3, 57.0)
    assert collisions.world_radius(c) == pytest.approx(0.3)


def test_hull_chunk_parent_mask_holds_until_clear_of_the_scaled_parent():
    """debris_chunk releases a chunk's parent mask once it is clear of the
    parent's CONTACT boundary; that boundary now follows the parent's scale,
    so the release must too, or the grind path abrades a scaled parent."""
    from engine.appc import debris_chunk as dc
    from tests.unit.test_debris_chunk import _real_parent, _tick
    parent = _real_parent()
    parent.SetScale(3.0)
    c = dc.spawn(5, parent, 200, (1.0, 0.0, 0.0), 0.5,
                 parent_mass=120.0, parent_occupied_cells=1000)
    p = parent.GetWorldLocation()
    unscaled = (c.GetRadius() + parent.GetBaseRadius()) * collisions.COLLISION_RADIUS_SCALE
    c.SetTranslateXYZ(p.x + unscaled + 0.01, p.y, p.z)   # clear only of the raw sphere
    _tick(0.0)
    assert parent.GetObjID() in collision_state.disabled_ids(c)
    clear = c.GetRadius() * collisions.COLLISION_RADIUS_SCALE \
        + collisions.contact_radius(parent)
    c.SetTranslateXYZ(p.x + clear + 0.01, p.y, p.z)
    _tick(0.0)
    assert collision_state.disabled_ids(c) == frozenset()


def test_radius_helpers_never_read_get_radius(monkeypatch):
    """effective_radius (radius x scale) reads the BASE, so the GetRadius flip
    cannot double-scale it. world_radius is NOT pinned here: it is
    GetRadius() (see test_world_radius_is_get_radius_for_objects)."""
    from engine.appc.objects import ObjectClass
    from engine.rocks.rock import effective_radius
    rock = _rock(1.2, 5.0)
    bare = _rock(1.0, 5.0)
    bare.SetRadius(0.0)                  # headless hardpoint rock: hull only
    bare.GetHull().SetRadius(0.8)

    def _boom(self):
        raise AssertionError("helper read GetRadius()")
    monkeypatch.setattr(ObjectClass, "GetRadius", _boom)
    assert effective_radius(rock) == 1.2 * 5.0
    assert effective_radius(bare) == 0.8 * 5.0
