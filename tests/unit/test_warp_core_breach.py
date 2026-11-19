"""Tests for the warp-core breach (engine/appc/warp_core_breach.py; the queue
native since Stage 9+10 Task C3, native/src/host/damage_queues.h).

The breach is a VFX-only dramatic layer: a shockwave ring + Internal hull
damage records growing at the core's world position (their growth is pinned
by tests/unit/test_warp_core_breach_visual.py). It deals NO damage of its own
-- collateral damage on death is BC's faithful m_splashDamage, applied by
engine.appc.splash_damage from ship_death.begin (see
tests/unit/test_splash_damage.py). This file guards that the breach spawns
its VFX once and never re-grows an AoE damage loop. Real ships and real
headless instances (tests/helpers/damage_queue_rig.py): the native queue
reads the ships' rows. The exact rows, chains and re-entrancy are R7's
(tests/unit/test_damage_queue_vectors.py)."""
import pytest

from engine.appc import shockwaves, warp_core_breach
from engine.appc.subsystems import subsystem_world_position
from tests.helpers.damage_queue_rig import rig as _rig


@pytest.fixture
def rig(monkeypatch):
    with _rig(monkeypatch) as r:
        yield r


def test_breach_deals_no_damage(rig, monkeypatch):
    """Regression sentinel: the breach must NEVER call combat.apply_hit. Damage
    on death is splash_damage's job now."""
    import engine.appc.combat as combat
    hits = []
    monkeypatch.setattr(combat, "apply_hit", lambda *a, **k: hits.append(a))
    src = rig.ship(0.0, 0.0)
    near = rig.ship(0.5, 0.0, radius=0.5)
    rig.realise(src)
    rig.realise(near)
    warp_core_breach.arm(src)
    for dt in (0.0, 0.5, 0.5):
        warp_core_breach.advance(dt, ship_instances=rig.instances)
    assert hits == []
    assert len(rig.named("hull_damage_add")) == 3


def test_arm_then_advance_spawns_vfx_once(rig):
    src = rig.ship()
    iid = rig.realise(src)
    warp_core_breach.arm(src)
    warp_core_breach.advance(0.0, ship_instances=rig.instances)
    assert len(shockwaves.render_data()) == 1
    assert [a[0] for a in rig.named("hull_damage_add")] == [iid]


def test_arm_is_single_fire(rig):
    src = rig.ship()
    warp_core_breach.arm(src)
    warp_core_breach.arm(src)        # duplicate arm ignored
    assert warp_core_breach.armed() == [src]
    warp_core_breach.advance(0.0)
    warp_core_breach.advance(0.0)    # already breached, no re-detonate
    warp_core_breach.arm(src)        # breached: ignored
    assert warp_core_breach.armed() == []
    assert warp_core_breach.breached() == [src]
    assert len(shockwaves.render_data()) == 1


def test_no_core_ship_never_detonates(rig):
    src = rig.ship(core=None)
    rig.realise(src)
    warp_core_breach.arm(src)
    warp_core_breach.advance(0.0, ship_instances=rig.instances)
    assert shockwaves.render_data() == []
    assert rig.calls == []
    assert warp_core_breach.breached() == [src]


def test_reset_clears_state(rig):
    src = rig.ship()
    warp_core_breach.arm(src)
    warp_core_breach.reset()
    warp_core_breach.advance(0.0)
    assert shockwaves.render_data() == []
    assert warp_core_breach.armed() == warp_core_breach.breached() == []


def test_breach_radius_is_forty_gu():
    # Single source of truth for the visual ring radius.
    assert warp_core_breach.BREACH_RADIUS_GU == 40.0


def test_detonate_spawns_one_shockwave_at_core_center(rig):
    src = rig.ship(2.0, 0.0, core=(0.0, 0.0, 0.0))
    warp_core_breach.detonate(src)
    (shock,) = shockwaves.render_data()
    # Core at body origin on a ship at (2,0,0) -> world (2,0,0).
    assert shock["world_center"] == pytest.approx((2.0, 0.0, 0.0))
    assert shock["max_radius"] == warp_core_breach.BREACH_RADIUS_GU
    assert shock["lifetime"] == shockwaves.SHOCKWAVE_LIFETIME
    assert shock["set"] is src.GetContainingSet()
    centre = subsystem_world_position(src.GetPowerSubsystem(), src)
    (row,) = rig.named("shockwave")
    assert row[0] == (centre.x, centre.y, centre.z)


def test_detonate_no_longer_has_spawn_fireball():
    assert not hasattr(warp_core_breach, "_spawn_fireball")


def test_detonate_lays_the_first_core_record(rig):
    src = rig.ship()
    iid = rig.realise(src)
    warp_core_breach.detonate(src, ship_instances=rig.instances)
    assert [a[0] for a in rig.named("hull_damage_add")] == [iid]
    assert [w["next"] for w in warp_core_breach.growing()] == [1]


def test_the_drain_calls_the_module_detonate_by_name(rig, monkeypatch):
    """The module's ``detonate`` stays the patch point (a test's stub runs
    instead of the native body), called with the advance's map."""
    seen = []
    monkeypatch.setattr(warp_core_breach, "detonate",
                        lambda ship, ship_instances=None: seen.append(
                            (ship, ship_instances)))
    a, b = rig.ship(), rig.ship(5.0, 0.0)
    warp_core_breach.arm(a)
    warp_core_breach.arm(b)
    warp_core_breach.advance(0.0, ship_instances=rig.instances)
    assert seen == [(a, rig.instances), (b, rig.instances)]
    assert shockwaves.render_data() == []
