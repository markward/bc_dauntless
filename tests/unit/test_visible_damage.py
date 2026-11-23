"""Tests for the BC visible-damage API -> Internal hull-damage records
(engine/appc/visible_damage.py + DamageableObject delegators; the queue
native since Stage 9+10 Task C3, native/src/host/damage_queues.h).

Every authored (AddObjectDamageVolume, DamageTool) and runtime (AddDamage,
the death cascade) volume becomes one Internal record through the host's own
hull_damage_add body. The native advance reads the ships' rows and probes
the REAL mesh, so these run on real ships with real headless instances
(tests/helpers/damage_queue_rig.py); the records are the native observer's
(the arguments the body was handed). Points well outside the hull make the
probes miss (the record keeps the resolved point); the mesh tests aim at the
hull. The exact rows and re-entrancy are R7's
(tests/unit/test_damage_queue_vectors.py)."""
import pytest
from tests.helpers import swallow_observer

from engine import host_io
from engine.appc import internal_blast, plating_dials, visible_damage
from engine.appc.math import TGPoint3
from tests.helpers import obj_members
from tests.helpers.damage_queue_rig import rig as _rig

MIN_HOLE_RADIUS_GU = visible_damage.MIN_HOLE_RADIUS_GU


@pytest.fixture
def rig(monkeypatch):
    with _rig(monkeypatch) as r:
        yield r


@pytest.fixture(autouse=True)
def _clean():
    visible_damage.reset()
    plating_dials.reset_state()
    yield
    visible_damage.reset()
    plating_dials.reset_state()


def _hole(influ, strength, radius_mod=1.0):
    """The record radius visible_damage gives a volume: its floor, capped by
    a cap that scales with strength / 600 (Ruling 5)."""
    floor = max(MIN_HOLE_RADIUS_GU, influ) * radius_mod
    rel = max(visible_damage.ADD_DAMAGE_HOLE_SCALE_MIN,
              min(visible_damage.ADD_DAMAGE_HOLE_SCALE_MAX, strength / 600.0))
    return min(floor, internal_blast.ADD_DAMAGE_MAX_HOLE_GU * rel)


def _adds(rig):
    return rig.named("hull_damage_add")


def _drain(rig):
    """advance on a clock that never moves: the budget never holds (a first
    trace builds the mesh's BVH, which alone can spend 3 ms of wall clock;
    the budget is test_visible_damage_budget.py's)."""
    visible_damage.advance(0.0, rig.instances, clock=lambda: 0.0)


# ── Body-frame authored volumes ─────────────────────────────────────────────

def test_body_volume_emits_an_internal_record_at_its_world_point(rig):
    """A DamageTool volume (AddObjectDamageVolume) is an Internal record,
    rest-frame (it opts out of the posed part attribution)."""
    ship = rig.ship()
    iid = rig.realise(ship)
    visible_damage.queue_body_volume(ship, 20.0, 0.0, 0.0, 0.5, 300.0)
    visible_damage.advance(0.0, rig.instances)
    ((i, point, normal, radius, wear, kind, rest),) = _adds(rig)
    assert i == iid
    assert point == pytest.approx((20.0, 0.0, 0.0))   # identity, at the origin
    assert normal == pytest.approx((1.0, 0.0, 0.0))   # outward radial (unit)
    assert radius == pytest.approx(_hole(0.5, 300.0))
    assert kind == 3, "an Internal record"
    assert wear > 0.0
    assert rest is True
    # The probe asked the REST skin.
    assert [a[4] for a in rig.named("ray_trace_mesh")] == [True]


def test_body_volume_respects_ship_position_and_rotation(rig):
    # 90 deg about Z: body (20,0,0) -> world (0,20,0), offset by the ship.
    ship = rig.ship(10.0, -5.0, 2.0, rot_z=3.14159265358979 / 2.0)
    rig.realise(ship)
    visible_damage.queue_body_volume(ship, 20.0, 0.0, 0.0, 0.5, 300.0)
    visible_damage.advance(0.0, rig.instances)
    ((_i, point, normal, _r, _w, _k, _rest),) = _adds(rig)
    assert point == pytest.approx((10.0, 15.0, 2.0))   # loc + R.(20,0,0)
    assert normal == pytest.approx((0.0, 1.0, 0.0))


def test_radius_modifier_scales_the_floor(rig):
    # Strength 1800 lifts the cap (3 x 0.35 GU) clear of the floor, so the
    # floor is what sizes the record.
    plain, scaled = rig.ship(), rig.ship(40.0, 0.0)
    scaled.SetVisibleDamageRadiusModifier(2.0)
    rig.realise(plain)
    rig.realise(scaled)
    visible_damage.queue_body_volume(plain, 20.0, 0.0, 0.0, 0.1, 1800.0)
    visible_damage.queue_body_volume(scaled, 20.0, 0.0, 0.0, 0.1, 1800.0)
    _drain(rig)
    r_plain, r_scaled = (a[3] for a in _adds(rig))
    assert r_plain == pytest.approx(MIN_HOLE_RADIUS_GU)
    assert r_scaled == pytest.approx(MIN_HOLE_RADIUS_GU * 2.0)


# ── Deferral until the render instance is realized ──────────────────────────

def test_defers_until_instance_realized_then_emits_once(rig):
    ship = rig.ship()
    visible_damage.queue_body_volume(ship, 20.0, 0.0, 0.0, 0.5, 300.0)
    visible_damage.advance(0.1, rig.instances)        # not yet realized
    assert _adds(rig) == []
    assert [e["age"] for e in visible_damage.entries()] == [0.1]
    rig.realise(ship)
    visible_damage.advance(0.1, rig.instances)        # emits exactly once...
    assert len(_adds(rig)) == 1
    visible_damage.advance(0.1, rig.instances)        # ...never again
    assert len(_adds(rig)) == 1
    assert visible_damage.entries() == []


def test_unrealized_entry_ages_out(rig):
    ship = rig.ship()
    visible_damage.queue_body_volume(ship, 20.0, 0.0, 0.0, 0.5, 300.0)
    visible_damage.advance(visible_damage.MAX_PENDING_AGE + 1.0, rig.instances)
    assert _adds(rig) == []
    assert visible_damage.entries() == []


def test_unrealized_ship_keeps_pending_and_never_raises():
    """No map entry (or no map at all): kept, nothing emitted, no raise --
    any object can be queued (the checks are Python's)."""
    ship = object()
    visible_damage.queue_body_volume(ship, 1.0, 0.0, 0.0, 0.5, 300.0)
    visible_damage.advance(0.1, ship_instances={})            # unmapped ship
    visible_damage.advance(0.1, ship_instances=None)          # no map at all
    (e,) = visible_damage.entries()
    assert e["ship"] is ship and e["age"] == pytest.approx(0.2)


def test_runtime_add_damage_is_attributed_to_the_posed_part(rig):
    """AddDamage (the death cascade) lands at posed-time points: the binding
    attributes it (rest_frame False) and probes the posed skin."""
    ship = rig.ship(10.0, 0.0)
    rig.realise(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(33.0, 4.0, 0.0), 0.6, 600.0)
    visible_damage.advance(0.0, rig.instances)
    assert [a[6] for a in _adds(rig)] == [False]
    assert [a[4] for a in rig.named("ray_trace_mesh")] == [False, False]


def test_world_carve_passes_point_through_with_radial_normal(rig):
    ship = rig.ship(10.0, 0.0)
    rig.realise(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(10.0, 30.0, 0.0), 0.6, 600.0)
    visible_damage.advance(0.0, rig.instances)
    ((_i, point, normal, *_),) = _adds(rig)
    assert point == pytest.approx((10.0, 30.0, 0.0))
    assert normal == pytest.approx((0.0, 1.0, 0.0))


def test_clear_for_drops_only_that_ships_pending():
    a, b = object(), object()
    visible_damage.queue_body_volume(a, 1, 0, 0, 0.5, 1)
    visible_damage.queue_body_volume(b, 1, 0, 0, 0.5, 1)
    visible_damage.clear_for(a)
    assert [e["ship"] for e in visible_damage.entries()] == [b]


def test_none_ship_is_ignored():
    visible_damage.queue_body_volume(None, 1, 0, 0, 0.5, 1)
    visible_damage.queue_world_hole(None, TGPoint3(0, 0, 0), 0.5, 1)
    visible_damage.queue_body_scuff(None, 0, 0, 0, 0.5)
    assert visible_damage.entries() == []


# ── DamageableObject delegators ─────────────────────────────────────────────

def test_damageable_object_methods_route_to_visible_damage():
    from engine.appc.objects import DamageableObject

    obj = DamageableObject()
    obj.SetTranslateXYZ(0.0, 0.0, 0.0)

    obj.AddObjectDamageVolume(1.0, 0.0, 0.0, 0.5, 300.0)
    assert len(visible_damage.entries()) == 1

    obj.SetVisibleDamageRadiusModifier(2.0)
    assert obj_members.get(obj, "vis_dmg_radius_mod") == pytest.approx(2.0)
    obj.SetVisibleDamageStrengthModifier(3.0)
    assert obj_members.get(obj, "vis_dmg_strength_mod") == \
        pytest.approx(3.0)

    obj.DamageRefresh()          # no-op, must not raise
    obj.AddDamage(TGPoint3(1.0, 2.0, 3.0), 0.4, 600.0)
    assert [e["kind"] for e in visible_damage.entries()] == ["body", "world"]

    obj.RemoveVisibleDamage()    # clears this object's pending volumes
    assert visible_damage.entries() == []


# ── The true surface: a probe that hits the hull ────────────────────────────

def _surface(ship):
    """A point on the hull top and its normal, by a real trace straight
    down onto the ship's centre."""
    iid = ship._rig_iid
    hit = host_io.ray_trace_mesh(iid, (0.0, 0.0, 30.0), (0.0, 0.0, -1.0), 60.0)
    assert hit is not None
    return hit


def test_world_carve_snaps_to_the_mesh_surface_and_its_normal(rig):
    """A hole just above the hull: the record lands ON the traced skin with
    its normal, not at the given point with the radial guess."""
    ship = rig.ship()
    ship._rig_iid = rig.realise(ship)
    (px, py, pz), _n, _t = _surface(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(px, py, pz + 0.2), 0.6, 600.0)
    visible_damage.advance(0.0, rig.instances)
    probes = rig.named("ray_trace_mesh")
    assert len(probes) == 2 and probes[-1][5] is not None
    (hp, hn, _ht) = probes[-1][5]
    ((_i, point, normal, *_),) = _adds(rig)
    assert point == pytest.approx(hp)
    n = TGPoint3(*hn)
    n.Unitize()
    assert normal == pytest.approx((n.x, n.y, n.z))
    assert normal[2] > 0.5, "the hull top faces up"


def test_a_raising_probe_is_swallowed_and_the_record_dropped_silently(
        rig, monkeypatch):
    """A stale instance: the probe raises (swallowed as BC's
    'probe hull surface point/normal'); the record for the stale id is
    dropped by the body, as host_io dropped it."""
    from engine import dev_mode
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda ctx, exc=None, *a, **k: logged.append(
                                   (ctx, type(exc).__name__)))
    ship = rig.ship()
    rig.instances[ship] = rig.models.stale()
    visible_damage.queue_world_hole(ship, TGPoint3(0.0, 0.0, 5.0), 0.6, 600.0)
    visible_damage.advance(0.0, rig.instances)
    assert logged == [("probe hull surface point/normal", "RuntimeError")] * 2
    assert len(_adds(rig)) == 1          # handed to the body, which drops it
    assert visible_damage.entries() == []


# ── Collision scuffs (a decal, no record) ───────────────────────────────────

def test_body_scuff_emits_a_scuff_decal_in_world_space(rig):
    ship = rig.ship(5.0, 0.0, rot_z=3.14159265358979 / 2.0)
    iid = rig.realise(ship)
    visible_damage.queue_body_scuff(ship, 20.0, 0.0, 0.0, radius_gu=0.4,
                                    tangent_body=(1.0, 0.0, 0.0),
                                    intensity=0.8, dent=0.5)
    visible_damage.advance(0.0, rig.instances)
    ((i, point, normal, radius, intensity, wclass, _t, kw),) = \
        rig.named("damage_decal_add")
    assert i == iid
    assert point == pytest.approx((5.0, 20.0, 0.0))
    assert normal == pytest.approx((0.0, 1.0, 0.0))
    assert (radius, intensity, wclass) == pytest.approx((0.4, 0.8, 2))
    assert kw["world_tangent"] == pytest.approx((0.0, 1.0, 0.0))
    assert kw["dent"] == 0.5
    assert _adds(rig) == []


@pytest.mark.parametrize("tangent, message", [
    ((1.0, 0.0), "not enough values to unpack (expected 3, got 2)"),
    ((1.0, 0.0, 0.0, 9.0), "too many values to unpack (expected 3)"),
])
def test_a_scuff_tangent_not_of_length_3_is_logged_and_dropped_in_advance(
        rig, monkeypatch, tangent, message):
    """C3 review m-1: the deleted Python stored `tuple(float(c) for c in
    tangent_body)` as given and unpacked it (`tx, ty, tz = ...`) after the
    probes, inside advance's swallow: a short OR long tangent queues, is
    kept and read back as given while unrealised, then is logged 'visible
    damage advance' and dropped -- never raised at queue time, never
    truncated. A good scuff behind it still lands."""
    from engine import dev_mode
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda ctx, exc=None, *a, **k: logged.append(
                                   (ctx, type(exc).__name__, str(exc))))
    ship = rig.ship(5.0, 0.0)
    visible_damage.queue_body_scuff(ship, 20.0, 0.0, 0.0, radius_gu=0.4,
                                    tangent_body=tangent)
    visible_damage.queue_body_scuff(ship, 20.0, 0.0, 0.0, radius_gu=0.4)
    visible_damage.advance(0.25, rig.instances)                # unrealised
    assert [e["tangent"] for e in visible_damage.entries()] == [
        tangent, (1.0, 0.0, 0.0)]
    rig.realise(ship)
    visible_damage.advance(0.0, rig.instances, budget_ms=1e9)   # both
    assert logged == [("visible damage advance", "ValueError", message)]
    assert len(rig.named("damage_decal_add")) == 1
    # The bad entry probed like the good one before the unpack failed.
    probes = rig.named("ray_trace_mesh")
    half = len(probes) // 2
    assert probes and probes[:half] == probes[half:]
    assert visible_damage.entries() == []


def test_body_scuff_defers_until_the_instance_is_realized(rig):
    ship = rig.ship()
    visible_damage.queue_body_scuff(ship, 20.0, 0.0, 0.0, radius_gu=0.4)
    visible_damage.advance(0.0, rig.instances)
    assert rig.named("damage_decal_add") == []
    rig.realise(ship)
    visible_damage.advance(0.0, rig.instances)
    assert len(rig.named("damage_decal_add")) == 1


# ── AddDamage -> an Internal hole record (Ruling 5) ─────────────────────────

def _world_holes(rig, *strengths, radius=1.0):
    ship = rig.ship(10.0, 0.0)
    rig.realise(ship)
    for s in strengths:
        visible_damage.queue_world_hole(ship, TGPoint3(13.0, 30.0, 0.0), radius, s)
    _drain(rig)
    return _adds(rig)


def test_add_damage_leaves_an_internal_hole_record(rig):
    ship = rig.ship(10.0, 0.0)
    rig.realise(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(13.0, 30.0, 0.0), 0.6, 600.0)
    visible_damage.queue_world_hole(ship, TGPoint3(13.0, 30.0, 0.0), 0.1, 150.0)
    _drain(rig)
    assert rig.named("damage_decal_add") == [], "no Internal decal any more"
    big, small = _adds(rig)
    assert big[5] == 3
    assert big[3] == pytest.approx(internal_blast.ADD_DAMAGE_MAX_HOLE_GU)   # capped
    assert small[3] == pytest.approx(min(max(MIN_HOLE_RADIUS_GU, 0.1),
                                         internal_blast.ADD_DAMAGE_MAX_HOLE_GU * 0.5))
    rooms = 4.5 + 0.7 * (6.0 - 4.5)
    assert big[4] == pytest.approx(rooms), "600: torn into the rooms, decks hold"
    assert small[4] == pytest.approx(rooms)


def test_ordinary_death_holes_stay_below_deck_break(rig):
    d = plating_dials.current()
    for c in _world_holes(rig, 420.0, 600.0, 960.0, 1079.0):
        assert d["breach_wear"] < c[4] < d["deck_break_wear"]
        assert c[4] == pytest.approx(d["breach_wear"] + 0.7 * (
            d["deck_break_wear"] - d["breach_wear"]))


def test_the_big_tier_blows_through(rig):
    assert [c[4] for c in _world_holes(rig, 1080.0, 1560.0)] == pytest.approx(
        [internal_blast.STRENGTH] * 2)


def test_room_wear_follows_the_live_dials(rig):
    """The dials are pushed to the native queue on every change."""
    plating_dials.set_values({"breach_wear": 3.0, "deck_break_wear": 8.0})
    assert _h_plating() == (3.0, 8.0)
    assert _world_holes(rig, 600.0)[0][4] == pytest.approx(3.0 + 0.7 * 5.0)
    plating_dials.reset_state()
    assert _h_plating() == (4.5, 6.0)


def _h_plating():
    import _dauntless_host as _h
    return _h.dq_plating()


def test_the_hole_cap_scales_with_strength(rig):
    cap = internal_blast.ADD_DAMAGE_MAX_HOLE_GU
    radii = [c[3] for c in _world_holes(rig, 150.0, 420.0, 1200.0, 6000.0,
                                        radius=5.0)]
    assert radii == pytest.approx([cap * 0.5, cap * 0.7, cap * 2.0, cap * 3.0]), \
        "clamp(s / 600, 0.5, 3)"


def test_hole_scale_sizes_only_the_visible_entry():
    """The hole scale (the death cascade's blast size; C state since C
    runtime phase 2 Task 12 slice 3, death_native.h) scales the queued
    visible radius and strength while it is set, never after."""
    import _dauntless_host as _hd
    ship = object()
    prev = _hd.death_hole_scale(2.0)
    try:
        assert _hd.death_hole_scale() == 2.0
        visible_damage.queue_world_hole(ship, TGPoint3(1.0, 0.0, 0.0), 0.5, 600.0)
    finally:
        _hd.death_hole_scale(prev)
    visible_damage.queue_world_hole(ship, TGPoint3(1.0, 0.0, 0.0), 0.5, 600.0)
    scaled, plain = visible_damage.entries()
    assert (scaled["influ"], scaled["strength"]) == pytest.approx((1.0, 1200.0))
    assert (plain["influ"], plain["strength"]) == pytest.approx((0.5, 600.0))
    assert _hd.death_hole_scale() == 1.0


def test_add_damage_asks_for_severed_parts(rig, monkeypatch):
    """Once its Internal record is in the store, the part check runs (a dying
    ship sheds parts like a fighting one): after the add, once, with the map."""
    from engine.appc import hull_breakup
    monkeypatch.setattr(hull_breakup, "after_wear",
                        lambda ship, iid, si=None: rig.calls.append(
                            ("wear", (ship, iid, si))))
    ship = rig.ship(10.0, 0.0)
    iid = rig.realise(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(13.0, 30.0, 0.0), 0.6, 600.0)
    visible_damage.advance(0.0, rig.instances)
    names = [n for n, _ in rig.calls if n in ("hull_damage_add", "wear")]
    assert names == ["hull_damage_add", "wear"]
    assert rig.calls[-1][1] == (ship, iid, rig.instances)
