"""Task 4 of the host_io façade refactor: the combat/damage subsystem's native
hit/damage touches route through the engine.host_io wrappers (the single
manifest-validated guard point), not a raw _dauntless_host handle threaded via
host=.

Since Stage 9+10 Task D5 a hit's presentation (HIT_PRESENT) is native: it
calls the host's binding bodies in C (native/src/host/hit_present.h), not the
host_io wrappers, so these tests observe it through the TEST-ONLY
presentation observer.
"""
from engine.appc import combat
from engine.appc.math import TGPoint3
from engine.appc import effect_queue


def test_apply_hit_shield_hit_routes_through_host_io(monkeypatch):
    """A shields-absorbed hit fires the shield flash (HIT_PRESENT's native
    body since Stage 9+10 Task D5: the host's shield_hit body, observed),
    with the ship row's renderer instance id and the impact point. A real
    ship: the body reads its row."""
    import _dauntless_host as _h
    from engine.appc import hit_feedback
    from tests.helpers import fake_instances
    from tests.helpers.hit_present_spy import observe, ship as make_ship
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)
    ship = make_ship("Shielded")
    iid = _h.create_instance(0)
    try:
        fake_instances.make({ship: iid})
        point = TGPoint3(0.0, 1.0, 0.0)  # FRONT face — body +Y.
        combat.apply_hit(ship, damage=30.0, hit_point=point, source=None,
                         normal=None, ship_instances={ship: iid},
                         weapon_type="torpedo")
        effect_queue.boundary()             # the tick boundary
    finally:
        _h.destroy_instance(iid)

    assert len(calls.shield_hits) == 1, "apply_hit did not flash the shields"
    c = calls.shield_hits[0]
    got = c["instance_id"]
    assert (got.index, got.generation) == (iid.index, iid.generation)
    assert c["point"] == (0.0, 1.0, 0.0)
    # (0,0,0,0) is the sentinel that tells the shield pass to use the ship's
    # registered ShieldGlowColor.
    assert c["rgba"] == (0.0, 0.0, 0.0, 0.0)
    # Seed is weapon-dependent (a torpedo is one push; a phaser fills all 8
    # ShieldState slots per second), so read it from the resolver rather than
    # pinning the number.
    from engine.appc.hit_feedback import shield_impact_intensity
    assert c["intensity"] == shield_impact_intensity("torpedo")


def test_apply_hit_shield_flash_skipped_without_instance(monkeypatch):
    """No renderer instance mapping -> shield flash skipped, host_io.shield_hit
    is never called, and apply_hit does not raise. A real ship whose FRONT
    face absorbs the hit."""
    from engine.appc import hit_feedback
    from tests.helpers.hit_present_spy import observe, ship as make_ship
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)

    ship = make_ship("Shielded")
    ship.GetShields().SetCurrentShields(0, 1000.0)
    combat.apply_hit(ship, damage=30.0, hit_point=TGPoint3(0.0, 1.0, 0.0),
                     source=None, normal=None, ship_instances=None,
                     weapon_type="torpedo")
    effect_queue.boundary()             # the tick boundary
    assert calls.hits, "the hit was presented"
    assert calls.hits[0]["absorbed_shields"] > 0.0    # a face absorbed it
    assert calls.shield_hits == []
