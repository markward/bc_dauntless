import App
from engine.appc import collision_state
import pytest
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.planet import Planet_Create
from tests.helpers.one_set import share_one_set


def _reset_app_state():
    App.g_kSetManager._sets.clear()


@pytest.fixture(autouse=True)
def _isolate():
    _reset_app_state()
    yield
    _reset_app_state()


def _ship(x, mass, vx, radius=1.0):
    s = ShipClass()
    s.SetTranslateXYZ(x, 0.0, 0.0)
    s.SetRadius(radius)
    s.SetMass(mass)
    s.SetVelocity(TGPoint3(vx, 0.0, 0.0))
    return s


def test_resolve_body_ship_is_movable_with_inverse_mass():
    from engine.appc.collisions import _resolve_body
    b = _resolve_body(_ship(5.0, 1000.0, 3.0))
    assert b.is_movable is True
    assert b.inv_mass == pytest.approx(1.0 / 1000.0)
    assert b.center.x == pytest.approx(5.0)
    assert b.radius == pytest.approx(1.0)
    assert b.velocity.x == pytest.approx(3.0)


def test_resolve_body_zero_mass_ship_uses_fallback():
    from engine.appc.collisions import _resolve_body, COLLISION_FALLBACK_MASS
    s = ShipClass(); s.SetRadius(1.0)  # mass defaults to 0.0
    b = _resolve_body(s)
    assert b.inv_mass == pytest.approx(1.0 / COLLISION_FALLBACK_MASS)


def test_resolve_body_planet_is_immovable():
    from engine.appc.collisions import _resolve_body
    p = Planet_Create(170.0, "")
    p.SetTranslateXYZ(0.0, 0.0, 0.0)
    b = _resolve_body(p)
    assert b.is_movable is False
    assert b.inv_mass == 0.0
    assert b.velocity.x == 0.0
    assert b.velocity.y == 0.0
    assert b.velocity.z == 0.0


def test_overlay_vec_returns_none_for_fresh_ship():
    # TGObject.__getattr__ returns a truthy stub for unknown attributes;
    # _overlay_vec must bypass that and return None for a never-collided ship.
    from engine.appc.collisions import _overlay_vec
    assert _overlay_vec(ShipClass()) is None


def test_add_overlay_creates_zero_vector_then_accumulates():
    s = ShipClass()
    collision_state.add_overlay(s, 0.0, 0.0, 0.0)
    cv = collision_state.overlay(s)
    assert (cv.x, cv.y, cv.z) == (0.0, 0.0, 0.0)
    collision_state.add_overlay(s, 1.0, 2.0, 3.0)
    cv = collision_state.overlay(s)
    assert (cv.x, cv.y, cv.z) == (1.0, 2.0, 3.0)


def test_resolve_body_includes_collision_overlay_in_velocity():
    from engine.appc.collisions import _resolve_body
    s = _ship(0.0, 1000.0, 2.0)
    collision_state.set_overlay(s, TGPoint3(5.0, 0.0, 0.0))
    b = _resolve_body(s)
    assert b.velocity.x == pytest.approx(7.0)  # 2.0 thrust + 5.0 overlay


def test_ke_damage_scales_with_velocity_squared():
    from engine.appc.collisions import _ke_damage
    inv_sum = 1.0 / 500.0  # mu = 500
    d1 = _ke_damage(inv_sum, -10.0)
    d2 = _ke_damage(inv_sum, -20.0)
    assert d2 == pytest.approx(4.0 * d1)


def test_symmetric_head_on_equal_opposite_impulse():
    from engine.appc.collisions import _resolve_body, _respond_pair
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(1.5, 1000.0, -10.0)  # overlapping (dist 1.5 < r 1 + r 1)
    ba, bb = _resolve_body(a), _resolve_body(b)
    hit = _respond_pair(ba, bb)
    assert hit is not None
    # Equal masses -> equal & opposite overlays along +/-x.
    assert collision_state.overlay(a).x == pytest.approx(-collision_state.overlay(b).x)
    assert collision_state.overlay(a).x < 0.0   # A (left) pushed further left
    assert collision_state.overlay(b).x > 0.0   # B (right) pushed further right


def test_mismatched_mass_light_ship_recoils_more():
    from engine.appc.collisions import _resolve_body, _respond_pair
    light = _ship(0.0, 1000.0, +10.0)
    heavy = _ship(1.5, 5000.0, -10.0)
    _respond_pair(_resolve_body(light), _resolve_body(heavy))
    assert abs(collision_state.overlay(light).x) > abs(collision_state.overlay(heavy).x)


def test_ship_vs_immovable_planet_bounces_planet_fixed():
    from engine.appc.collisions import _resolve_body, _respond_pair, _overlay_vec
    ship = _ship(0.0, 1000.0, +10.0)
    planet = Planet_Create(2.0, "")
    planet.SetTranslateXYZ(2.3, 0.0, 0.0)  # dist 2.3 < 0.8*(1+2) = 2.4 scaled boundary
    pre = planet.GetTranslate().x
    _respond_pair(_resolve_body(ship), _resolve_body(planet))
    assert collision_state.overlay(ship).x < 0.0          # ship recoils
    assert planet.GetTranslate().x == pytest.approx(pre)  # planet unmoved
    assert _overlay_vec(planet) is None              # planet got no impulse


def test_receding_pair_is_ignored():
    from engine.appc.collisions import _resolve_body, _respond_pair, _overlay_vec
    a = _ship(0.0, 1000.0, -10.0)   # moving away from b
    b = _ship(1.5, 1000.0, +10.0)
    hit = _respond_pair(_resolve_body(a), _resolve_body(b))
    assert hit is None
    assert _overlay_vec(a) is None and _overlay_vec(b) is None


def test_non_overlapping_pair_is_ignored():
    from engine.appc.collisions import _resolve_body, _respond_pair
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(50.0, 1000.0, -10.0)  # far apart
    assert _respond_pair(_resolve_body(a), _resolve_body(b)) is None


def test_radius_scale_allows_closer_approach_before_trigger():
    """Inside the raw bounding-sphere sum (2.0) but outside the scaled
    boundary (0.8 * 2.0 = 1.6) -> no collision yet. Pins the 20% grace
    window that compensates for generous bounding spheres."""
    from engine.appc.collisions import _resolve_body, _respond_pair, _overlay_vec
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(1.7, 1000.0, -10.0)  # 1.6 < dist 1.7 < 2.0
    hit = _respond_pair(_resolve_body(a), _resolve_body(b))
    assert hit is None
    assert _overlay_vec(a) is None and _overlay_vec(b) is None


def test_respond_pair_invokes_apply_hit_for_both_ships(monkeypatch):
    import engine.appc.combat as combat
    calls = []
    monkeypatch.setattr(combat, "apply_hit",
                        lambda ship, dmg, *a, **k: calls.append((ship, dmg)))
    from engine.appc.collisions import _resolve_body, _respond_pair
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(1.5, 1000.0, -10.0)
    _respond_pair(_resolve_body(a), _resolve_body(b))
    assert len(calls) == 2
    assert {id(a), id(b)} == {id(calls[0][0]), id(calls[1][0])}
    assert all(dmg > 0.0 for _, dmg in calls)


def test_contact_point_refined_to_mesh_when_host_present(monkeypatch):
    """With renderer instance ids, each ship's collision damage lands on ITS
    OWN mesh surface (via host_io.ray_trace_mesh) with the mesh normal, not the
    bounding-sphere point — mirroring the weapons hit path. Task 4: the mesh
    trace routes through host_io, so we patch host_io.ray_trace_mesh."""
    from engine import host_io
    import engine.appc.combat as combat
    captured = []
    monkeypatch.setattr(
        combat, "apply_hit",
        lambda ship, dmg, hit_point, source=None, *, normal=None, **k:
            captured.append((ship, hit_point, normal)))

    def _fake_trace(iid, origin, direction, max_dist):
        # Encode which ship was traced in the surface point's x (= iid),
        # and return a distinctive mesh normal.
        return ((float(iid), 7.0, 7.0), (0.0, 0.0, 1.0), 0.5)

    monkeypatch.setattr(host_io, "ray_trace_mesh", _fake_trace)

    from engine.appc.collisions import _resolve_body, _respond_pair
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(1.5, 1000.0, -10.0)
    insts = {a: 11, b: 22}
    _respond_pair(_resolve_body(a), _resolve_body(b),
                  ship_instances=insts)

    pts = {id(ship): hp for ship, hp, _n in captured}
    # Each ship's contact point came from its OWN mesh trace (iid-encoded x).
    assert pts[id(a)].x == 11.0 and pts[id(a)].y == 7.0
    assert pts[id(b)].x == 22.0 and pts[id(b)].y == 7.0
    # Mesh surface normal propagated to apply_hit for both ships.
    for _ship_obj, _hp, n in captured:
        assert (n.x, n.y, n.z) == (0.0, 0.0, 1.0)


def test_apply_overlay_moves_and_decays():
    from engine.appc.collisions import _apply_overlay_all, COLLISION_DECAY_TAU
    import math
    s = _ship(0.0, 1000.0, 0.0)
    collision_state.set_overlay(s, TGPoint3(6.0, 0.0, 0.0))
    dt = 1.0 / 60.0
    _apply_overlay_all([s], dt)
    assert s.GetTranslate().x == pytest.approx(6.0 * dt)
    assert collision_state.overlay(s).x == pytest.approx(6.0 * math.exp(-dt / COLLISION_DECAY_TAU))


def test_apply_overlay_skips_objects_without_overlay():
    from engine.appc.collisions import _apply_overlay_all
    s = _ship(3.0, 1000.0, 0.0)
    _apply_overlay_all([s], 1.0 / 60.0)
    assert s.GetTranslate().x == pytest.approx(3.0)        # unmoved
    assert collision_state.overlay(s) is None    # not created


def test_resolve_collisions_returns_one_hit_per_overlapping_pair():
    from engine.appc.collisions import resolve_collisions
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(1.5, 1000.0, -10.0)
    c = _ship(50.0, 1000.0, 0.0)   # isolated
    share_one_set(a, b, c)
    hits = resolve_collisions([a, b, c])
    assert len(hits) == 1


def test_overlap_persistence_applies_damage_once(monkeypatch):
    import engine.appc.combat as combat
    calls = []
    monkeypatch.setattr(combat, "apply_hit", lambda *a, **k: calls.append(1))
    from engine.appc.collisions import resolve_collisions
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(1.5, 1000.0, -10.0)
    share_one_set(a, b)
    resolve_collisions([a, b])   # approaching: 2 hits
    n_after_first = len(calls)
    # After the first resolve, de-penetration separates the pair to exactly
    # touching (dist == sum_r), so the second resolve finds no overlap and
    # applies no further damage — verifying no repeat-damage across frames.
    resolve_collisions([a, b])
    assert n_after_first == 2
    assert len(calls) == 2


def test_iter_collidables_yields_ships_and_planets_only():
    from tests.helpers.collision_diff import iter_collidables
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "test")
    ship = _ship(0.0, 1000.0, 0.0)
    planet = Planet_Create(170.0, ""); planet.SetTranslateXYZ(500.0, 0.0, 0.0)
    pSet.AddObjectToSet(ship, "Ship")
    pSet.AddObjectToSet(planet, "Planet")
    found = set(id(o) for o in iter_collidables())
    assert id(ship) in found
    assert id(planet) in found
    assert len(found) == 2  # nothing else (e.g. stubs) leaked through the filter


def test_iter_collidables_skips_zero_radius():
    from tests.helpers.collision_diff import iter_collidables
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "test")
    ship = ShipClass()  # radius defaults to 0.0
    pSet.AddObjectToSet(ship, "Ship")
    assert list(iter_collidables()) == []


def test_tick_collisions_resolves_live_set_pair():
    from engine.appc.collisions import tick_collisions
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "test")
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(1.5, 1000.0, -10.0)
    pSet.AddObjectToSet(a, "A")
    pSet.AddObjectToSet(b, "B")
    hits = tick_collisions(1.0 / 60.0)
    assert len(hits) == 1
    assert collision_state.overlay(a).x < 0.0 and collision_state.overlay(b).x > 0.0


def test_tick_collisions_disabled_flag_suppresses_all_effects():
    import _dauntless_host
    import engine.dev_combat_cheats as cheats
    from engine.appc.collisions import tick_collisions, _overlay_vec
    original_dev = getattr(_dauntless_host, "developer_mode", False)
    _dauntless_host.developer_mode = True
    cheats.reset()
    cheats.set_disable_collisions(True)
    try:
        pSet = App.SetClass_Create()
        App.g_kSetManager.AddSet(pSet, "test")
        a = _ship(0.0, 1000.0, +10.0)
        b = _ship(1.5, 1000.0, -10.0)
        pSet.AddObjectToSet(a, "A")
        pSet.AddObjectToSet(b, "B")
        hits = tick_collisions(1.0 / 60.0, ship_instances=None)
        assert hits == []                  # no pair resolved
        assert _overlay_vec(a) is None      # no impulse injected
        assert _overlay_vec(b) is None
    finally:
        cheats.reset()
        _dauntless_host.developer_mode = original_dev


def test_resolve_body_immobile_ship_is_treated_as_immovable():
    from engine.appc.collisions import _resolve_body
    s = _ship(0.0, 500.0, 7.0, radius=2.0)
    s.SetStatic(True)
    b = _resolve_body(s)
    assert b.is_movable is False
    assert b.inv_mass == 0.0
    assert b.velocity.x == 0.0 and b.velocity.y == 0.0 and b.velocity.z == 0.0


def test_ship_vs_immobile_ship_bounces_mover_leaves_anchor_fixed():
    # Mirror of test_ship_vs_immovable_planet_bounces_planet_fixed, but the
    # fixed body is a SetStatic ship instead of a planet.
    from engine.appc.collisions import _resolve_body, _respond_pair
    anchor = _ship(0.0, 500.0, 0.0, radius=2.0)
    anchor.SetStationary(1)
    mover = _ship(3.0, 100.0, -10.0, radius=2.0)  # approaching along -x
    anchor_pos_before = anchor.GetTranslate()
    _respond_pair(_resolve_body(anchor), _resolve_body(mover))
    # Anchor unmoved (de-penetration only shoves the mover).
    ap = anchor.GetTranslate()
    assert (ap.x, ap.y, ap.z) == pytest.approx(
        (anchor_pos_before.x, anchor_pos_before.y, anchor_pos_before.z))
    # Anchor gains no collision overlay; mover does.
    assert collision_state.overlay(anchor) is None
    assert collision_state.overlay(mover) is not None


def _live_pair():
    """Approaching, overlapping ship pair registered in a live set."""
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "test")
    a = _ship(0.0, 1000.0, +10.0)
    b = _ship(1.5, 1000.0, -10.0)
    pSet.AddObjectToSet(a, "A")
    pSet.AddObjectToSet(b, "B")
    return a, b


def test_set_collisions_on_false_excludes_object_from_resolution(monkeypatch):
    # The stage's damage entries are C since native App layer Stage 11+12
    # Task C4: observed through native_collisions._damage_observer (each
    # entry's arguments), not combat.apply_hit, which the walk no longer
    # calls (Track C fix round 1, C-m5).
    from engine.appc import native_collisions
    calls = []
    monkeypatch.setattr(native_collisions, "_damage_observer",
                        lambda args, kw: calls.append(args[0]))
    from engine.appc.collisions import tick_collisions, _overlay_vec
    a, b = _live_pair()
    b.SetCollisionsOn(0)
    hits = tick_collisions(1.0 / 60.0)
    assert hits == []                   # no pair resolved
    assert _overlay_vec(a) is None      # no impulse injected on either side
    assert _overlay_vec(b) is None
    assert calls == []                  # no collision damage applied


def test_set_collisions_on_true_restores_resolution():
    from engine.appc.collisions import tick_collisions
    a, b = _live_pair()
    b.SetCollisionsOn(0)
    assert tick_collisions(1.0 / 60.0) == []
    b.SetCollisionsOn(1)
    hits = tick_collisions(1.0 / 60.0)
    assert len(hits) == 1
    assert collision_state.overlay(a).x < 0.0 and collision_state.overlay(b).x > 0.0


def test_can_collide_tracks_set_collisions_on():
    from engine.appc.objects import DamageableObject
    obj = DamageableObject()
    assert obj.CanCollide() == 1        # default TRUE
    obj.SetCollisionsOn(0)
    assert obj.CanCollide() == 0
    obj.SetCollisionsOn(1)
    assert obj.CanCollide() == 1


def test_set_collisions_on_safe_on_bare_object():
    # Pure flag: no set membership, no radius, no physics body required.
    from engine.appc.objects import DamageableObject
    obj = DamageableObject()
    obj.SetCollisionsOn(0)
    obj.SetCollisionsOn(1)


def test_disabled_object_still_decays_existing_overlay():
    from engine.appc.collisions import tick_collisions, _overlay_vec
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "test")
    a = _ship(0.0, 1000.0, 0.0)
    collision_state.set_overlay(a, TGPoint3(5.0, 0.0, 0.0))
    pSet.AddObjectToSet(a, "A")
    a.SetCollisionsOn(0)
    tick_collisions(1.0 / 60.0)
    # Overlay application runs before the per-object filter, so an existing
    # knockback still plays out and decays (same semantics as the dev toggle).
    assert a.GetTranslate().x > 0.0
    assert _overlay_vec(a).x < 5.0


def test_disabling_one_object_leaves_other_pairs_colliding():
    from engine.appc.collisions import tick_collisions, _overlay_vec
    a, b = _live_pair()
    pSet = App.g_kSetManager.GetSet("test")
    c = _ship(0.75, 1000.0, 0.0)  # overlaps both a and b
    pSet.AddObjectToSet(c, "C")
    c.SetCollisionsOn(0)
    hits = tick_collisions(1.0 / 60.0)
    assert len(hits) == 1               # a-b still resolves; c excluded
    assert {id(hits[0][0]), id(hits[0][1])} == {id(a), id(b)}
    assert _overlay_vec(c) is None


def test_tick_collisions_disabled_still_decays_existing_overlay():
    import _dauntless_host
    import engine.dev_combat_cheats as cheats
    from engine.appc.collisions import tick_collisions, _overlay_vec
    from engine.appc.math import TGPoint3
    original_dev = getattr(_dauntless_host, "developer_mode", False)
    _dauntless_host.developer_mode = True
    cheats.reset()
    cheats.set_disable_collisions(True)
    try:
        pSet = App.SetClass_Create()
        App.g_kSetManager.AddSet(pSet, "test")
        a = _ship(0.0, 1000.0, 0.0)
        collision_state.set_overlay(a, TGPoint3(5.0, 0.0, 0.0))
        pSet.AddObjectToSet(a, "A")
        tick_collisions(1.0 / 60.0, ship_instances=None)
        # Overlay path runs before the gate, so the existing overlay decays.
        assert _overlay_vec(a).x < 5.0
    finally:
        cheats.reset()
        _dauntless_host.developer_mode = original_dev


def test_enable_collisions_with_disables_and_reenables_pair():
    from engine.appc.collisions import _collision_disabled_ids
    a = _ship(0.0, 100.0, 0.0)
    b = _ship(1.0, 100.0, 0.0)

    # Fresh objects: empty disabled set, safe against the _Stub trap.
    assert _collision_disabled_ids(a) == set()

    a.EnableCollisionsWith(b, 0)          # disable a<->b
    assert b.GetObjID() in _collision_disabled_ids(a)

    a.EnableCollisionsWith(b, 1)          # re-enable
    assert b.GetObjID() not in _collision_disabled_ids(a)


def test_enable_collisions_with_is_idempotent():
    from engine.appc.collisions import _collision_disabled_ids
    a = _ship(0.0, 100.0, 0.0)
    b = _ship(1.0, 100.0, 0.0)
    a.EnableCollisionsWith(b, 0)
    a.EnableCollisionsWith(b, 0)          # twice
    assert len(_collision_disabled_ids(a)) == 1
    a.EnableCollisionsWith(b, 1)
    a.EnableCollisionsWith(b, 1)          # remove twice: no error
    assert _collision_disabled_ids(a) == set()


def test_resolve_collisions_skips_disabled_pair_either_direction():
    from engine.appc.collisions import resolve_collisions
    # Two overlapping, approaching ships that WOULD collide.
    a = _ship(0.0, 100.0, +10.0, radius=2.0)
    b = _ship(1.5, 100.0, -10.0, radius=2.0)

    # Disable from a's side only; skip must still be symmetric.
    a.EnableCollisionsWith(b, 0)
    share_one_set(a, b)        # else the set gate, not the mask, skips them
    hits = resolve_collisions([a, b])
    assert hits == []
    assert collision_state.overlay(a) is None
    assert collision_state.overlay(b) is None


def test_resolve_collisions_disabled_pair_leaves_other_pairs_colliding():
    from engine.appc.collisions import resolve_collisions
    # radius 2 each: boundary 0.8*(2+2)=3.2. Positions 0/1.6/3.2 make a-b and
    # b-c overlap (dist 1.6 < 3.2) while a-c sits exactly on the boundary
    # (dist 3.2, excluded), so only the two adjacent pairs are candidates.
    # Velocities a:+10, b:0, c:-10 make BOTH adjacent pairs approaching.
    a = _ship(0.0, 100.0, +10.0, radius=2.0)
    b = _ship(1.6, 100.0, 0.0, radius=2.0)
    c = _ship(3.2, 100.0, -10.0, radius=2.0)
    a.EnableCollisionsWith(b, 0)               # only a<->b disabled
    share_one_set(a, b, c)
    hits = resolve_collisions([a, b, c])
    pairs = {frozenset((id(x), id(y))) for (x, y, *_rest) in hits}
    assert frozenset((id(a), id(b))) not in pairs   # skipped
    assert frozenset((id(b), id(c))) in pairs        # still collides


def _warping_ship(x, mass, vx, radius=1.0, state=None):
    from engine.appc.subsystems import WarpEngineSubsystem
    s = _ship(x, mass, vx, radius)
    s.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Engines"))
    if state is not None:
        s.GetWarpEngineSubsystem().SetWarpState(state)
    return s


def test_warping_ship_is_not_collidable():
    from engine.appc.collisions import _collisions_enabled
    from engine.appc.subsystems import WarpEngineSubsystem
    s = _warping_ship(0.0, 1000.0, 0.0, state=WarpEngineSubsystem.WES_WARPING)
    assert _collisions_enabled(s) is False


def test_ship_out_of_warp_is_collidable_again():
    from engine.appc.collisions import _collisions_enabled
    from engine.appc.subsystems import WarpEngineSubsystem
    s = _warping_ship(0.0, 1000.0, 0.0, state=WarpEngineSubsystem.WES_WARPING)
    s.GetWarpEngineSubsystem().SetWarpState(WarpEngineSubsystem.WES_NOT_WARPING)
    assert _collisions_enabled(s) is True


def test_warp_suppression_does_not_stomp_the_sdk_collision_flag():
    # CanCollide() is the ONLY collision getter any SDK script can read. Warp
    # suppression is an engine overlay and must leave it alone.
    from engine.appc.subsystems import WarpEngineSubsystem
    s = _warping_ship(0.0, 1000.0, 0.0, state=WarpEngineSubsystem.WES_WARPING)
    assert s.CanCollide() == 1


def test_sdk_collisions_off_composes_with_warp_rather_than_being_overridden():
    # M-2.2: the two gates must COMPOSE, not have one override the other —
    # exercised at every combination, including WHILE warping (the prior
    # version of this test only asserted after clearing warp, so it never
    # actually exercised composition during warp and passed even before the
    # warp gate was wired in at all).
    from engine.appc.collisions import _collisions_enabled
    from engine.appc.subsystems import WarpEngineSubsystem
    s = _warping_ship(0.0, 1000.0, 0.0, state=WarpEngineSubsystem.WES_WARPING)

    s.SetCollisionsOn(0)
    assert _collisions_enabled(s) is False   # SDK flag off + warping

    s.GetWarpEngineSubsystem().SetWarpState(WarpEngineSubsystem.WES_NOT_WARPING)
    assert _collisions_enabled(s) is False   # warp clears; the flag still holds

    s.SetCollisionsOn(1)
    assert _collisions_enabled(s) is True    # flag back on, not warping


def test_planet_stays_collidable_the_stub_trap():
    # A Planet has no GetWarpEngineSubsystem: TGObject.__getattr__ returns a
    # TRUTHY _Stub, and _Stub != WES_NOT_WARPING is True. A duck-typed warp
    # predicate would make every planet in the game non-collidable.
    from engine.appc.collisions import _collisions_enabled
    p = Planet_Create(170.0, "")
    assert _collisions_enabled(p) is True


def test_warping_ship_is_excluded_from_pair_resolution():
    # Head-on overlap that WOULD collide: a warping ship generates no contact,
    # while the same pair out of warp does.
    from engine.appc.collisions import _collisions_enabled, resolve_collisions
    from engine.appc.subsystems import WarpEngineSubsystem
    a = _warping_ship(0.0, 1000.0, 10.0, radius=5.0,
                      state=WarpEngineSubsystem.WES_WARPING)
    b = _ship(4.0, 1000.0, -10.0, radius=5.0)
    share_one_set(a, b)
    live = [o for o in (a, b) if _collisions_enabled(o)]
    assert live == [b]
    assert resolve_collisions(live) == []

    a.GetWarpEngineSubsystem().SetWarpState(WarpEngineSubsystem.WES_NOT_WARPING)
    assert resolve_collisions([a, b]) != []


# ── Narrow phase: a hull is its PIECES, not one model-wide sphere ────────────
# The root sphere is a broad phase only. A BC hull is concave — a starbase's
# docking bay is a void between structures — and its model-wide bound is
# generous besides (the AABB corner distance, up to sqrt(3)x the true radius for
# a roughly spherical model). Responding on the root overlap alone means a ship
# that is visibly clear of a station registers a hit: live symptom was hull
# ticking down while parked, with the range readout showing 0.00 km because the
# surface distance had already gone negative.
#
# When both objects carry authored per-shape bounds, the response must fire only
# where actual pieces overlap.

def _piece_ship(x, mass, vx, radius, pieces):
    """`pieces` are (offset_x, radius) in WORLD units at scale 1; converted to
    the raw model (NIF) units cache_hull_bound_spheres expects."""
    from engine.appc.hull_bounds import cache_hull_bound_spheres
    s = _ship(x, mass, vx, radius=radius)
    inv = 1.0 / 0.01
    cache_hull_bound_spheres(
        s, [(off * inv, 0.0, 0.0, r * inv) for off, r in pieces])
    return s


def test_overlapping_root_spheres_with_no_overlapping_pieces_do_not_collide():
    """THE false positive. Root spheres of radius 10 at 15 apart overlap, but
    each hull's actual mass is a small piece at its own centre, 15 apart and
    only 1 across — nowhere near touching."""
    from engine.appc.collisions import _resolve_body, _respond_pair
    a = _piece_ship(0.0, 1000.0, +10.0, radius=10.0, pieces=[(0.0, 1.0)])
    b = _piece_ship(15.0, 1000.0, -10.0, radius=10.0, pieces=[(0.0, 1.0)])

    hit = _respond_pair(_resolve_body(a), _resolve_body(b))

    assert hit is None
    assert collision_state.overlay(a) is None
    assert collision_state.overlay(b) is None


def test_overlapping_pieces_still_collide():
    """The guard: descending to pieces must not switch collisions off. Same
    root spheres, but now each hull's piece is big enough to actually meet.
    Centres 15 apart, effective reach (10+10)*COLLISION_RADIUS_SCALE = 16."""
    from engine.appc.collisions import _resolve_body, _respond_pair
    a = _piece_ship(0.0, 1000.0, +10.0, radius=10.0, pieces=[(0.0, 10.0)])
    b = _piece_ship(15.0, 1000.0, -10.0, radius=10.0, pieces=[(0.0, 10.0)])

    hit = _respond_pair(_resolve_body(a), _resolve_body(b))

    assert hit is not None
    assert collision_state.overlay(a).x < 0.0
    assert collision_state.overlay(b).x > 0.0


def test_an_offset_piece_is_what_decides_contact():
    """Pieces are positioned, not just sized: a hull whose mass sits off to one
    side collides only on that side. Pins that the offset is honoured rather
    than every piece being treated as centred.

    Hull centres are 15 apart and closing. Facing pieces at world 5 and 10 are
    5 apart with an effective reach of (4+4)*COLLISION_RADIUS_SCALE = 6.4, so
    they meet. The only thing that changes below is A's offset.
    """
    from engine.appc.collisions import _resolve_body, _respond_pair
    facing_b = [(-5.0, 4.0)]                       # B's mass toward A: world 10

    near = _piece_ship(0.0, 1000.0, +10.0, radius=10.0, pieces=[(5.0, 4.0)])
    b1 = _piece_ship(15.0, 1000.0, -10.0, radius=10.0, pieces=facing_b)
    assert _respond_pair(_resolve_body(near), _resolve_body(b1)) is not None

    # Same everything, but A's mass is on its FAR side: world -5 vs 10, 15
    # apart against the same 6.4 reach -> nothing touches.
    away = _piece_ship(0.0, 1000.0, +10.0, radius=10.0, pieces=[(-5.0, 4.0)])
    b2 = _piece_ship(15.0, 1000.0, -10.0, radius=10.0, pieces=facing_b)
    assert _respond_pair(_resolve_body(away), _resolve_body(b2)) is None


def test_objects_without_pieces_keep_the_root_sphere_behaviour():
    """Fall back, don't fail open. Planets, asteroids and anything unrealized
    have no authored pieces and must still collide on their bounds."""
    from engine.appc.collisions import _resolve_body, _respond_pair
    a = _ship(0.0, 1000.0, +10.0, radius=10.0)
    b = _ship(15.0, 1000.0, -10.0, radius=10.0)

    assert _respond_pair(_resolve_body(a), _resolve_body(b)) is not None


def test_one_sided_pieces_still_fall_back_to_the_root_sphere():
    """A ship with pieces hitting a planet without them: we cannot descend a
    hierarchy that only one side has, so the pair keeps the broad-phase
    answer rather than silently never colliding."""
    from engine.appc.collisions import _resolve_body, _respond_pair
    a = _piece_ship(0.0, 1000.0, +10.0, radius=10.0, pieces=[(0.0, 1.0)])
    b = _ship(15.0, 1000.0, -10.0, radius=10.0)

    assert _respond_pair(_resolve_body(a), _resolve_body(b)) is not None
