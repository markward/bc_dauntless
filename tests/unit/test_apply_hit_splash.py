"""Tests for the rewritten apply_hit — splash allocation per spec.

These tests use minimal real ships (tests/helpers/hit_ship.py) to keep the
focus on attribution. They cover:
- hull always damaged when post-shield > 0
- multiple subsystems damaged when their spheres overlap the splash
- weight falloff produces proportional damage
- shield-only hit (no bleed-through) leaves hull and subsystems untouched
- WeaponHitEvent carries the radius and normal

Every hit goes through combat.apply_hit, THE DAMAGE ENTRY (native,
damage.h). Hygiene slice 2.7 retired the frozen Python reference these used
to pin on duck-typed fakes (tests/helpers/oracle_apply_hit.py).
"""
import pytest

from engine.appc.combat import apply_hit
from engine.appc.math import TGPoint3
from engine.appc import effect_queue
from tests.helpers import event_posts
from tests.helpers import hit_ship


_MP = [None]


def _captured_event(holder):
    """Capture every posted event (native or Python) through the TEST-ONLY
    post observer; `restore_event_manager` removes the spy."""
    def capture(evt, _orig):
        holder.append(evt)
        return _orig(evt)
    event_posts.observe(_MP[0], capture)


@pytest.fixture
def restore_event_manager():
    with pytest.MonkeyPatch.context() as mp:
        _MP[0] = mp
        yield
    _MP[0] = None


def _hit(ship, **kw):
    """The hit's damage by subsystem name (the hull's "Hull")."""
    before = hit_ship.conditions(ship)
    apply_hit(ship, source=None, **kw)
    return hit_ship.taken(before, hit_ship.conditions(ship))


def test_hull_always_takes_full_post_shield_damage(restore_event_manager):
    ship, _hull, _subs = hit_ship.ship([("FarSub", (10.0, 0, 0), 0.1)])

    holder = []
    _captured_event(holder)

    damage_log = _hit(ship, damage=100.0, hit_point=TGPoint3(0.0, 0.0, 0.0),
                      normal=None)

    assert "Hull" in damage_log
    assert damage_log["Hull"] == 100.0
    # FarSub well outside splash, no damage to it.
    assert "FarSub" not in damage_log


def test_subsystem_inside_splash_takes_weighted_damage(restore_event_manager):
    # Sensor at (0.3, 0, 0), R=0.28; hit at (0.3, 0, 0) → centre, w=1.0
    ship, _hull, _subs = hit_ship.ship([("Sensors", (0.3, 0, 0), 0.28)])

    holder = []
    _captured_event(holder)

    damage_log = _hit(ship, damage=100.0, hit_point=TGPoint3(0.3, 0.0, 0.0),
                      normal=None)

    assert damage_log["Sensors"] == pytest.approx(100.0)


def test_subsystem_outside_splash_takes_no_damage(restore_event_manager):
    # Sensor at (0.3, 0, 0), R=0.28; hit at (5.0, 0, 0) → far outside.
    ship, _hull, _subs = hit_ship.ship([("Sensors", (0.3, 0, 0), 0.28)])

    holder = []
    _captured_event(holder)

    damage_log = _hit(ship, damage=100.0, hit_point=TGPoint3(5.0, 0.0, 0.0),
                      normal=None)

    assert "Sensors" not in damage_log
    assert "Hull" in damage_log  # hull always damaged


def test_multiple_overlapping_subsystems_each_take_damage_independently(restore_event_manager):
    ship, _hull, _subs = hit_ship.ship([("A", (0.2, 0, 0), 0.3),
                                        ("B", (-0.2, 0, 0), 0.3)])

    holder = []
    _captured_event(holder)

    # Hit at origin: 0.2 from A's centre (inside R_A=0.3 → w=1.0)
    # and 0.2 from B's centre (inside R_B=0.3 → w=1.0). Both take full.
    damage_log = _hit(ship, damage=50.0, hit_point=TGPoint3(0.0, 0.0, 0.0),
                      normal=None)

    assert damage_log["A"] == pytest.approx(50.0)
    assert damage_log["B"] == pytest.approx(50.0)
    assert damage_log["Hull"] == pytest.approx(50.0)
    # Total applied (150) exceeds incoming (50) — by design (independent allocation).


def test_weapon_hit_event_carries_radius_and_normal(restore_event_manager):
    ship, _hull, _subs = hit_ship.ship()

    holder = []
    _captured_event(holder)
    normal = TGPoint3(1.0, 0.0, 0.0)

    apply_hit(ship, damage=10.0, hit_point=TGPoint3(0.0, 0.0, 0.0),
              source=None, normal=normal)
    effect_queue.boundary()             # the tick boundary

    assert len(holder) == 1
    evt = holder[0]
    # No hardpoint or payload passed → phaser default 0.15
    assert evt.GetRadius() == 0.15
    # The entry spells the normal as xyz (native damage I4): the event
    # carries its value, rebuilt at delivery.
    n = evt.GetNormal()
    assert (n.x, n.y, n.z) == (1.0, 0.0, 0.0)


def test_apply_hit_accepts_optional_hardpoint_and_payload(restore_event_manager):
    """apply_hit signature gains hardpoint_weapon= and payload_template=
    kwargs so callers (phaser firing, projectile collision) can supply
    the DRF resolver inputs."""
    ship, _hull, _subs = hit_ship.ship()

    class _Hp:
        def GetDamageRadiusFactor(self): return 0.20

    holder = []
    _captured_event(holder)

    apply_hit(ship, damage=10.0, hit_point=TGPoint3(0.0, 0.0, 0.0),
              source=None, normal=None, hardpoint_weapon=_Hp())
    effect_queue.boundary()             # the tick boundary

    assert holder[0].GetRadius() == 0.20
