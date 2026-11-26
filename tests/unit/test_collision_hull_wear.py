"""Collisions must reach the hull's plating wear.

WHY THIS FILE EXISTS. Live report 2026-09-09: ramming a ship left no visible
damage, and nothing in the suite covered the collision -> hull-damage path at
all: ``test_collisions.py::test_an_impact_makes_a_damage_entry_for_both_ships``
MONKEYPATCHES ``combat.apply_hit``, so coverage stopped exactly at the
boundary in question. This pins the whole chain -- collisions ->
combat.apply_hit -> HIT_PRESENT (native, Stage 9+10 D5) -> the wear -- end to
end, now that the hull's damage is layered plating wear (an HullDamageStore
record per hit) rather than the old voxel carve.

The wear THRESHOLD a collision must clear (hull_wear.COLLISION_MIN_HULL_DAMAGE,
an impact, never a scrape) is pinned by tests/unit/test_hull_wear.py.

The collision is the PRODUCTION stage (tests/helpers/collision_stage; T20
slice 20-J deleted the Python pair loop this drove): its damage entries are
C (native/src/host/collision_stops.h THE DAMAGE ENTRY).
"""
import pytest

from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
from engine.appc import effect_queue
from tests.helpers import part_check

# ships/Hardpoints/Galaxy.py: `Galaxy.SetMass(120.0)`. NOT in
# GlobalPropertyTemplates.py, which carries only 12 masses and no Galaxy.
GALAXY_MASS = 120.0


def _ship(x, mass, vx, radius=1.0):
    s = ShipClass()
    s.SetTranslateXYZ(x, 0.0, 0.0)
    s.SetRadius(radius)
    s.SetMass(mass)
    s.SetVelocity(TGPoint3(vx, 0.0, 0.0))
    # combat.apply_hit only sets absorbed_hull when the ship has a hull; a
    # bare ShipClass has none, and a fixture without one reports
    # absorbed_hull 0.0 and silently proves nothing. A real hull, not an
    # instance-patched GetHull: the native hit reads the mirror and no
    # longer obeys instance patches (spec Part A, phase 6 follow-up 3).
    # Too strong to die here, so the hit never starts a death.
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1.0e9)
    s.SetHull(hull)
    return s


@pytest.fixture
def wear_boundary(monkeypatch):
    """The plating wear HIT_PRESENT's native body sent (Stage 9+10 Task D5:
    the host_io.hull_damage_add calls it stands for, observed), each
    (instance_id, point, normal, radius, wear, kind); the mesh trace
    scripted, the after_wear callout stubbed, the clock pinned."""
    from engine import host_io
    from engine.appc import hit_feedback, hull_wear
    from tests.helpers import game_clock
    from tests.helpers.hit_present_spy import observe

    calls = observe(monkeypatch)
    monkeypatch.setattr(host_io, "ray_trace_mesh",
                        lambda iid, o, d, m: ((1.0, 0.0, 0.0),
                                              (0.0, 0.0, 1.0), 0.5))
    part_check.after_wear(monkeypatch, lambda *a, **k: [])
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    game_clock.pin(monkeypatch, 100.0)
    hull_wear.reset()

    class _Wear:
        def __iter__(self):
            return iter(a for a, _k in calls.wear)

        def __repr__(self):
            return repr(list(self))
    yield _Wear()
    hull_wear.reset()


def test_a_hard_collision_wears_both_hulls(wear_boundary):
    """Both ships in a kinetic impact get a plating-wear record.

    This is the assertion that was missing. It fails if anything in
    collisions -> combat.apply_hit -> HIT_PRESENT's native body -> the
    wear stops forwarding: a swallowed exception in the body,
    absorbed_hull never being set, or allow_structural_wear going False.
    """
    import _dauntless_host
    iid_a = _dauntless_host.create_instance(0)
    iid_b = _dauntless_host.create_instance(0)
    try:
        _run_collision(wear_boundary, iid_a, iid_b)
    finally:
        _dauntless_host.destroy_instance(iid_a)
        _dauntless_host.destroy_instance(iid_b)


def _run_collision(wear_boundary, iid_a, iid_b):
    from engine.appc import hit_feedback, damage_eligibility as de
    from tests.helpers import collision_stage as stage
    from tests.helpers import fake_instances
    hit_feedback.reset_decal_throttle()
    de.reset()

    # Closing speed 20 GU/s -- far above any wear threshold, so this test
    # measures REACHABILITY, not tuning.
    a = _ship(0.0, GALAXY_MASS, +10.0)
    b = _ship(1.5, GALAXY_MASS, -10.0)
    de.update([a, b])

    # The session map's door: each ship row's obj_iid (the body reads it).
    instances = fake_instances.make({a: iid_a, b: iid_b})
    try:
        assert stage.collide(a, b, ship_instances=instances)
    finally:
        stage.forget_sets()
    effect_queue.boundary()             # the tick boundary

    # positional signature: (instance_id, point, normal, radius, wear, kind)
    worn = {(c[0].index, c[0].generation): c[4] for c in wear_boundary}
    assert set(worn) == {(i.index, i.generation) for i in (iid_a, iid_b)}, (
        f"a collision must wear BOTH hulls; got {wear_boundary}")
    for iid, wear in worn.items():
        assert wear > 0.0, f"instance {iid} got a zero-wear record"
