"""apply_hit(splash_radius=...) overrides the resolved R_hit.

A subsystem placed beyond the default phaser radius (0.15 GU) but inside an
explicit 1.3 GU override must be damaged only when the override is supplied.

Every hit goes through combat.apply_hit, THE DAMAGE ENTRY (native,
damage.h), on a real ship (tests/helpers/hit_ship.py). Hygiene slice 2.7
retired the frozen Python reference these used to pin on duck-typed fakes
(tests/helpers/oracle_apply_hit.py).
"""
from engine.appc.combat import apply_hit
from engine.appc.math import TGPoint3
from tests.helpers import hit_ship


def _hit(ship, *args, **kw):
    """The hit's damage by subsystem name (the hull's "Hull")."""
    before = hit_ship.conditions(ship)
    apply_hit(ship, *args, **kw)
    return hit_ship.taken(before, hit_ship.conditions(ship))


def test_default_radius_does_not_reach_distant_subsystem():
    ship, _hull, _subs = hit_ship.ship([("Far", (0.5, 0, 0), 0.1)])
    damage_log = _hit(ship, 100.0, TGPoint3(0, 0, 0), source=None,
                      normal=None)
    assert "Far" not in damage_log


def test_override_radius_reaches_distant_subsystem():
    ship, _hull, _subs = hit_ship.ship([("Far", (0.5, 0, 0), 0.1)])
    damage_log = _hit(ship, 100.0, TGPoint3(0, 0, 0), source=None,
                      normal=None, splash_radius=1.3)
    # The point of this test is REACH: the override radius pulls a subsystem
    # into the splash that the weapon's own radius would not have touched.
    assert "Far" in damage_log
    # Once inside, it takes the FULL damage. This used to assert the weighted
    # share, 100 * (0.9/1.3) ≈ 69.2 — BC offers every overlapping subsystem the
    # full damage and sums the residuals. See test_subsystem_takes_full_residual.
    assert abs(damage_log["Far"] - 100.0) < 1e-6
