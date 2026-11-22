"""Task 4 of the host_io façade refactor: the combat/damage subsystem's native
hit/damage touches route through the engine.host_io wrappers (the single
manifest-validated guard point), not a raw _dauntless_host handle threaded via
host=.

Since Stage 9+10 Task D5 a hit's presentation (HIT_PRESENT) is native: it
calls the host's binding bodies in C (native/src/host/hit_present.h), not the
host_io wrappers, so these tests observe it through the TEST-ONLY
presentation observer.
"""
# Their targets are duck-typed fakes with no mirror row (native App layer
# Stage 3e Task 6: combat.apply_hit refuses those, damage_refusals no_row),
# so these pin the Python reference itself: the deleted combat._apply_hit,
# frozen as tests/helpers/oracle_apply_hit.py (C runtime phase 2 Task 12).
# tests/integration/test_native_damage_differential.py holds the native
# entry to that reference, step for step.
from tests.helpers import oracle_apply_hit  # noqa: E402
import pytest

from engine.appc import combat
from engine.appc.math import TGPoint3
from engine.appc import effect_queue


class _Shield:
    """Front face charged; ApplyDamage absorbs up to the charge, returns
    overflow. shields_online in apply_hit needs IsOn/IsDisabled/IsDestroyed."""
    def __init__(self, front_charge):
        self._c = [0.0] * 6
        self._c[0] = float(front_charge)
    def IsOn(self): return 1
    def IsDisabled(self): return 0
    def IsDestroyed(self): return 0
    def GetCurrentShields(self, face): return self._c[face]
    def ApplyDamage(self, face, dmg):
        absorb = min(self._c[face], dmg)
        self._c[face] -= absorb
        return dmg - absorb


class _Hull:
    def GetCondition(self): return 1000.0
    def IsDestroyed(self): return 0


class _Ship:
    def __init__(self, shields):
        self._shields = shields
        self._hull = _Hull()
        self._loc = TGPoint3(0.0, 0.0, 0.0)
    def GetHull(self): return self._hull
    def GetShields(self): return self._shields
    def GetWorldLocation(self): return self._loc
    def GetSubsystems(self): return []
    def DamageSystem(self, sub, amount, source=None): pass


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
        oracle_apply_hit.apply_hit(ship, damage=30.0, hit_point=point, source=None,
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
    is never called, and apply_hit does not raise."""
    from engine.appc import hit_feedback
    from tests.helpers.hit_present_spy import observe
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)

    ship = _Ship(_Shield(front_charge=1000.0))
    oracle_apply_hit.apply_hit(ship, damage=30.0, hit_point=TGPoint3(0.0, 1.0, 0.0),
                     source=None, normal=None, ship_instances=None,
                     weapon_type="torpedo")
    effect_queue.boundary()             # the tick boundary
    assert calls.hits, "the hit was presented"
    assert calls.shield_hits == []
