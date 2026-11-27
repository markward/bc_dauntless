"""Sustained and rotation-driven contact must damage the hull.

WHY THIS FILE EXISTS. Live report 2026-09-09: "I literally ground my ship into
another one using angular acceleration and nothing happened." Measured, two
mechanisms produced exactly that, and together they made grinding inert
regardless of force or duration:

1. ``_resolve_body`` built each body's velocity from ``GetVelocity()`` --
   linear centre-of-mass only. ``_current_angular_velocity`` was never read, so
   a ship spinning at 2 rad/s in contact reported body velocity (0, 0, 0) and
   ``_respond_pair`` returned None. The rigid-body contact velocity is
   ``v_cm + omega x r``; only the first term existed.
2. ``if v_rel >= 0.0: return None`` -- the "receding / resting" debounce --
   discarded a resting contact outright. Probed: 120 frames of pressing in at
   0.4 GU/s registered ONE hit, because the first frame's impulse flips the
   relative velocity to receding and every later frame bails.

The fix keeps the debounce governing IMPULSE and de-penetration -- it is doing
real work there, and an impulse that cannot change angular velocity would
re-fire every frame against a spinning ship and fling the pair apart -- and
adds a separate, dt-scaled GRIND channel driven by tangential slip at the
contact point, which is what abrasion physically is. A contact with no relative
motion still does nothing.

Each frame is the PRODUCTION stage (tests/helpers/collision_stage; T20 slice
20-J deleted the Python pair loop these tests drove, whose port is
native/src/combat/src/collision_step.cc); its damage entries are observed at
native_collisions._damage_observer.
"""
from tests.helpers import ship_members
from tests.helpers import collision_stage as stage
import pytest

from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from engine.appc import effect_queue

GALAXY_MASS = 120.0
FRAME = 1.0 / 60.0


def _ship(x, mass=GALAXY_MASS, vx=0.0, radius=1.0):
    s = ShipClass()
    s.SetTranslateXYZ(x, 0.0, 0.0)
    s.SetRadius(radius)
    s.SetMass(mass)
    s.SetVelocity(TGPoint3(vx, 0.0, 0.0))
    return s


@pytest.fixture(autouse=True)
def _isolate():
    stage.forget_sets()
    yield
    stage.forget_sets()


@pytest.fixture
def damage_calls(monkeypatch):
    """Capture the stage's damage entries -- its own output boundary
    (native_collisions._damage_observer: each entry's arguments, in
    combat.apply_hit's shape). The chain onward to host_io.hull_damage_add is
    pinned by test_collision_hull_wear.py; this file is about what
    collisions DECIDE."""
    from engine.appc import native_collisions
    calls = []
    monkeypatch.setattr(native_collisions, "_damage_observer",
                        lambda args, kw: calls.append((args[0], args[1])))
    return calls


def _grind(a, b, frames, dt=FRAME):
    """Run `frames` frames of the collision stage over the pair alone."""
    stage.forget_sets()
    stage.register(a, b)
    for _ in range(frames):
        stage.frame(dt)


def test_a_spinning_ship_in_contact_damages_the_hull(damage_calls):
    """Rotation-driven contact must register. With omega absent from the
    contact velocity this produced zero damage no matter how long it ran."""
    a = _ship(0.0)
    b = _ship(1.5)
    # Body-frame yaw; _current_angular_velocity is body frame (ship_motion
    # post-multiplies the delta), so the implementation must rotate it into
    # world space before crossing it with the contact arm.
    ship_members.put(a, _current_angular_velocity=TGPoint3(0.0, 0.0, 2.0))

    _grind(a, b, frames=60)   # one second of grinding

    total = sum(d for _s, d in damage_calls)
    assert total > 0.0, (
        "a ship spinning against another hull took zero damage over a full "
        "second of contact")


def test_sustained_contact_keeps_accruing_damage(damage_calls):
    """Pressing into a hull must keep damaging while there is relative motion.

    Before the grind channel this registered exactly ONE hit in 120 frames --
    the impulse flipped the pair to receding and the debounce swallowed the
    rest.
    """
    a = _ship(0.0)
    b = _ship(1.5)
    ship_members.put(a, _current_angular_velocity=TGPoint3(0.0, 0.0, 1.0))

    _grind(a, b, frames=10)
    after_10 = sum(d for _s, d in damage_calls)
    damage_calls.clear()

    a2 = _ship(0.0)
    b2 = _ship(1.5)
    ship_members.put(a2, _current_angular_velocity=TGPoint3(0.0, 0.0, 1.0))
    _grind(a2, b2, frames=60)
    after_60 = sum(d for _s, d in damage_calls)

    assert after_60 > after_10 * 3.0, (
        f"damage did not keep accruing: 10 frames -> {after_10}, "
        f"60 frames -> {after_60}")


def test_a_resting_contact_with_no_relative_motion_does_nothing(damage_calls):
    """The guard against the opposite failure: two hulls overlapping but
    perfectly still must not grind themselves apart."""
    a = _ship(0.0)
    b = _ship(1.5)
    _grind(a, b, frames=120)
    assert damage_calls == [], (
        f"a motionless resting contact produced {len(damage_calls)} damage "
        "events")


def test_grind_damage_is_frame_rate_independent(damage_calls):
    """Damage must come out of dt, not out of frame count -- otherwise the
    same manoeuvre hurts more on a faster machine."""
    a = _ship(0.0)
    b = _ship(1.5)
    ship_members.put(a, _current_angular_velocity=TGPoint3(0.0, 0.0, 1.0))
    _grind(a, b, frames=120, dt=1.0 / 120.0)   # 1 s at 120 fps
    fast = sum(d for _s, d in damage_calls)
    damage_calls.clear()

    a2 = _ship(0.0)
    b2 = _ship(1.5)
    ship_members.put(a2, _current_angular_velocity=TGPoint3(0.0, 0.0, 1.0))
    _grind(a2, b2, frames=30, dt=1.0 / 30.0)   # 1 s at 30 fps
    slow = sum(d for _s, d in damage_calls)

    assert fast == pytest.approx(slow, rel=0.02), (
        f"1 s of the same grind gave {fast} at 120 fps but {slow} at 30 fps")


def test_dt_zero_is_the_pre_existing_behaviour(damage_calls):
    """Every existing caller and test passes no dt. With dt == 0 the grind
    channel must contribute nothing, so their behaviour is unchanged."""
    a = _ship(0.0)
    b = _ship(1.5)
    ship_members.put(a, _current_angular_velocity=TGPoint3(0.0, 0.0, 2.0))
    _grind(a, b, frames=60, dt=0.0)
    assert damage_calls == []


def test_grinding_never_posts_a_collision_event(monkeypatch, damage_calls):
    """Abrasion must stay silent on the SDK event channel.

    ET_OBJECT_COLLISION is not cosmetic: MissionLib.FriendlyFireCollisionHandler
    treats one as a GAME OVER, and E7M2 has its own ShipsCollided handler. A
    grind posting an event per frame would end a mission the instant you
    scraped a friendly. The impact path still emits exactly as before.
    """
    import engine.appc.collisions as collisions
    events = []
    monkeypatch.setattr(collisions, "_emit_object_collision",
                        lambda *a, **k: events.append(a))
    monkeypatch.setattr(collisions, "_emit_cloaked_collision",
                        lambda *a, **k: None)

    a = _ship(0.0)
    b = _ship(1.5)
    ship_members.put(a, _current_angular_velocity=TGPoint3(0.0, 0.0, 2.0))
    _grind(a, b, frames=120)

    assert sum(d for _s, d in damage_calls) > 0.0, "fixture did not grind"
    assert events == [], (
        f"grinding posted {len(events)} collision event(s); "
        "FriendlyFireCollisionHandler would end the mission")


# RETIRED (T20 slice 20-J, decision J-3 (iii)):
# test_grind_contact_is_refined_to_the_mesh_like_an_impact patched
# host_io.ray_trace_mesh, the deleted Python loop's trace route; the C stop
# loop traces a grind like an impact natively (collision_stops.h THE HULL
# TRACE) and never calls it. Its behaviour on a real mesh is covered by the
# collision vectors' mesh_rock case (its "Grinder" ship grinds a real
# Galaxy mesh: tests/unit/test_collision_vectors.py
# test_case_replays[mesh_rock]).


# ── Negligible grinds (tuned after live test 2026-10-01) ─────────────────────
# A rock breakup's overlapping siblings ground at 1e-13..1e-12 damage per
# frame -- float noise -- and every one of those calls spawned hit VFX, smoke
# and a decal. A grind whose damage RATE (damage / dt) is below
# kGrindMinDamageRate hull points per second applies nothing at all, ships
# included. A rate, not a per-call amount: tick_collisions runs per render
# frame, so a per-call cutoff would drop calibrated grinds at high frame rates.


def _sliding(slip_gups, **kw):
    """A Galaxy pair (mu = 60) in contact, b sliding tangentially past a."""
    a = _ship(0.0, **kw)
    b = _ship(1.5, **kw)
    b.SetVelocity(TGPoint3(0.0, slip_gups, 0.0))
    return a, b


def test_grind_rate_threshold_dial():
    from engine.appc import collisions
    assert collisions.kGrindMinDamageRate == 1.0


@pytest.mark.parametrize("hz", [60.0, 144.0])
@pytest.mark.parametrize("slip", [0.5, 0.05])   # calibrated grind, docking nudge
def test_calibrated_grinds_survive_at_any_frame_rate(damage_calls, hz, slip):
    """COLLISION_GRIND_COEFF's calibration cases: 0.5 GU/s (75 pt/s) and the
    0.05 GU/s docking nudge (7.5 pt/s) -- 0.52 and 0.052 per frame at 144 Hz,
    under a per-call 1.0 but well above a 1.0 pt/s rate."""
    a, b = _sliding(slip)
    _grind(a, b, frames=int(hz), dt=1.0 / hz)
    total = sum(d for _s, d in damage_calls)
    assert total == pytest.approx(2.5 * 60.0 * slip * 2, rel=1e-6)  # both hulls, 1 s


def test_float_noise_grind_calls_no_apply_hit(damage_calls):
    a, b = _sliding(1e-12)
    _grind(a, b, frames=120)
    assert damage_calls == []


def _real_pair(slip):
    import App
    from tests.unit.test_rock_class import _make
    a = _make(App.GENUS_SHIP)
    b = _make(App.GENUS_SHIP)
    for s, x in ((a, 0.0), (b, 1.5)):
        s.SetRadius(1.0)
        s.SetTranslateXYZ(x, 0.0, 0.0)
        s.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    b.SetVelocity(TGPoint3(0.0, slip, 0.0))
    return a, b


def _vfx_spy(monkeypatch):
    """Every hit VFX spawned: a Python caller's (hit_vfx.spawn) and a hit's
    presentation (HIT_PRESENT's native hull visual since Stage 9+10 Task
    D5, observed)."""
    from engine.appc import hit_vfx
    from tests.helpers import presentation_observer
    spawns = []
    real = hit_vfx.spawn
    monkeypatch.setattr(hit_vfx, "spawn",
                        lambda *a, **k: spawns.append(1) or real(*a, **k))
    presentation_observer.add(
        monkeypatch,
        lambda kind, *a: spawns.append(1) if kind == "hit_vfx" else None)
    return spawns


def test_float_noise_grind_spawns_no_hit_vfx(monkeypatch):
    spawns = _vfx_spy(monkeypatch)
    a, b = _real_pair(1e-12)
    _grind(a, b, frames=60)
    assert spawns == []


def test_grind_above_threshold_behaves_exactly_as_before(monkeypatch):
    """Same scenario with the threshold at 0 (the old code) and at its dial:
    identical apply_hit calls, and hit VFX still spawn."""
    import engine.appc.collisions as collisions
    from engine.appc import native_collisions
    spawns = _vfx_spy(monkeypatch)
    runs = []
    dial = collisions.kGrindMinDamageRate
    try:
        for threshold in (0.0, dial):
            # The native step reads the pushed table (push_constants).
            monkeypatch.setattr(collisions, "kGrindMinDamageRate", threshold)
            native_collisions.push_constants()
            calls = []
            monkeypatch.setattr(native_collisions, "_damage_observer",
                                lambda args, kw: calls.append(args[1]))
            a, b = _real_pair(2.0)
            _grind(a, b, frames=30)
            effect_queue.boundary()             # the tick boundary
            runs.append(calls)
    finally:
        monkeypatch.setattr(collisions, "kGrindMinDamageRate", dial)
        native_collisions.push_constants()
    assert runs[0] and runs[0] == runs[1]
    assert spawns
