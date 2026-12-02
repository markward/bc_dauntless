"""Immunity flags and the boundary death check (spec
docs/superpowers/specs/2026-11-02-native-damage-design.md, rulings M1, M3,
M5, R2, R4, R5).

* M1: ShipClass.SetHurtable(0) -- the ship takes no damage.
  ShipClass.SetInvincible(1) -- damage lands, the ship never begins dying.
  ShipSubsystem.SetInvincible(1) -- that subsystem takes no damage.
* M3 + M5: a critical subsystem at 0 kills, from ANY condition write
  (DamageSystem, SetCondition, SetConditionPercentage, severance), but the
  check runs at the tick boundary (effect_queue.boundary), re-reading
  invincibility there -- E3M5's KillGonDev zeroes the hull, THEN sets the
  ship invincible, and the derelict must survive.
* R5: the zero crossings (hull cascade, breach arm) follow the same rule.
* R4: clearing invincibility does not kill retroactively.
"""
from tests.helpers import sub_members as _sm
import pytest

import App
import _dauntless_host as _h

from engine.appc import effect_queue, ship_death, subsystem_cascade, warp_core_breach
from engine.appc.combat import apply_hit
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import (HullSubsystem, PowerSubsystem,
                                    SensorSubsystem, ShieldSubsystem)
from tests.helpers.subsystem_stage import tick_subsystem
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import event_posts  # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    effect_queue.reset()
    subsystem_cascade.reset()
    warp_core_breach.reset()
    yield
    effect_queue.reset()
    subsystem_cascade.reset()
    warp_core_breach.reset()


def _ship(name="Keldon", hull_max=1000.0, face_max=1000.0):
    ship = ShipClass_Create(name)
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(hull_max)
    hull.SetCritical(1)
    ship.SetHull(hull)
    ss = ShieldSubsystem("Shield Generator")
    ss.SetMaxCondition(100.0)
    ss.SetDisabledPercentage(0.25)
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        ss.SetMaxShields(f, face_max)
    ship.SetShieldSubsystem(ss)
    obj_members.put(ship, _radius=20.0)
    ship.SetAlertLevel(ShipClass.YELLOW_ALERT)
    return ship


def _drop_shields(ship):
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        ship.GetShields().SetCurrentShields(f, 0.0)


# ── M1: what each flag means ──────────────────────────────────────────────────

def test_unhurtable_ship_takes_no_damage():
    ship = _ship()
    ship.SetHurtable(0)
    _drop_shields(ship)
    apply_hit(ship, 5000.0, TGPoint3(0, 10, 0), source=None)
    assert ship.GetHull().GetCondition() == 1000.0


def test_unhurtable_ship_shields_take_no_damage():
    ship = _ship()
    ship.SetHurtable(0)
    ship.GetShields().SetCurrentShields(0, 1000.0)
    apply_hit(ship, 300.0, TGPoint3(0, 10, 0), source=None)
    assert ship.GetShields().GetCurrentShields(0) == 1000.0


def test_invincible_ship_takes_damage():
    ship = _ship()
    ship.SetInvincible(1)
    _drop_shields(ship)
    apply_hit(ship, 400.0, TGPoint3(0, 10, 0), source=None)
    assert ship.GetHull().GetCondition() == 600.0


def test_invincible_ship_never_dies_at_hull_zero():
    ship = _ship()
    ship.SetInvincible(1)
    _drop_shields(ship)
    apply_hit(ship, 5000.0, TGPoint3(0, 10, 0), source=None)
    effect_queue.boundary()
    assert ship.GetHull().GetCondition() == 0.0
    assert ship.IsDying() == 0
    assert ship.IsDead() == 0


def test_invincible_ship_at_hull_zero_keeps_its_systems():
    """R5: no hull cascade (and no breach arm) for an invincible ship."""
    ship = _ship()
    ship.SetInvincible(1)
    ship.DamageSystem(ship.GetHull(), 5000.0)
    effect_queue.boundary()
    assert subsystem_cascade.entries() == []


# The breach is armed in C (death_native.cc route_zero_crossing, the
# plant's native _trigger_breach -> damage_queues::breach_arm), never through
# the module name: the live signal is the breach queue's readback, with a
# mortal twin that must arm (checkpoint A sweep A4, CPA-11).

def _reactor_ship(invincible):
    ship = _ship()
    core = PowerSubsystem("Warp Core")
    core.SetMaxCondition(500.0)
    ship.SetPowerSubsystem(core)
    ship.SetInvincible(invincible)
    return ship, core


def _reactor_to_zero_by_damage(invincible):
    ship, core = _reactor_ship(invincible)
    ship.DamageSystem(core, 900.0)
    effect_queue.boundary()
    return ship


def _reactor_destroyed_then_ticked(invincible):
    ship, core = _reactor_ship(invincible)
    _sm.put(core, _condition=0.0)                 # destroyed, by whatever path
    tick_subsystem(core, 1.0 / 60.0)
    effect_queue.boundary()
    return ship


def test_invincible_ship_reactor_at_zero_does_not_arm_a_breach():
    _reactor_to_zero_by_damage(1)
    assert warp_core_breach.armed() == []
    assert warp_core_breach.breached() == []


def test_mortal_ship_reactor_at_zero_arms_a_breach():
    """The twin: the same zero crossing on a mortal ship arms it."""
    ship = _reactor_to_zero_by_damage(0)
    assert warp_core_breach.armed() == [ship]


def test_invincible_ship_destroyed_reactor_does_not_breach_on_update():
    """The plant's own destroyed-reactor trigger (the plant's native tick, THE POWER PIECE ->
    _trigger_breach) honours invincibility too: no breach, no death."""
    ship = _reactor_destroyed_then_ticked(1)
    assert warp_core_breach.armed() == []
    assert warp_core_breach.breached() == []
    assert ship.IsDying() == 0


def test_mortal_ship_destroyed_reactor_breaches_on_update():
    """The twin: the same tick on a mortal ship arms the breach."""
    ship = _reactor_destroyed_then_ticked(0)
    assert warp_core_breach.armed() == [ship]


def test_invincible_subsystem_takes_nothing():
    ship = _ship()
    sensor = SensorSubsystem("Sensor Array")
    sensor.SetMaxCondition(400.0)
    sensor.SetRadius(5.0)
    _sm.put(sensor, _position=TGPoint3(0.0, 10.0, 0.0))
    ship.SetSensorSubsystem(sensor)
    sensor.SetInvincible(1)
    apply_hit(ship, 300.0, TGPoint3(0, 10, 0), source=None,
              splash_radius=5.0, bypass_shields=True)
    assert sensor.GetCondition() == 400.0
    assert ship.GetHull().GetCondition() < 1000.0


# ── M3 + M5: a critical subsystem at 0 kills, at the boundary ────────────────

def test_damage_system_kills_at_the_boundary_not_in_the_write():
    ship = _ship()
    ship.DamageSystem(ship.GetHull(), 5000.0)
    assert ship.IsDying() == 0            # not inside the write (M5)
    effect_queue.boundary()
    assert ship.IsDying() == 1


def test_set_condition_zero_on_the_hull_kills_at_the_boundary():
    ship = _ship()
    ship.GetHull().SetCondition(0.0)
    assert ship.IsDying() == 0
    effect_queue.boundary()
    assert ship.IsDying() == 1


def test_set_condition_percentage_zero_on_the_hull_kills_at_the_boundary():
    ship = _ship()
    ship.GetHull().SetConditionPercentage(0.0)
    effect_queue.boundary()
    assert ship.IsDying() == 1


def test_hull_zero_crossing_schedules_the_cascade_at_the_boundary():
    ship = _ship()
    ship.GetHull().SetCondition(0.0)
    assert subsystem_cascade.entries() == []
    effect_queue.boundary()
    assert [e["ship"] for e in subsystem_cascade.entries()] == [ship]


def test_non_critical_subsystem_at_zero_does_not_kill():
    ship = _ship()
    sensor = SensorSubsystem("Sensor Array")
    sensor.SetMaxCondition(100.0)
    ship.SetSensorSubsystem(sensor)
    sensor.SetCondition(0.0)
    effect_queue.boundary()
    assert ship.IsDying() == 0


def test_hull_zeroed_then_made_invincible_survives():
    """E3M5 KillGonDev: SetCondition(0) on the hull, then SetInvincible(1)."""
    ship = _ship()
    ship.GetHull().SetCondition(0)
    ship.SetInvincible(1)
    effect_queue.boundary()
    assert ship.IsDying() == 0
    assert subsystem_cascade.entries() == []


def test_hull_restored_before_the_boundary_does_not_die():
    """Ruling I1: a zero crossing is decided at the boundary, like the death
    (M5). A hull dipped to 0 and restored before it schedules no cascade, so
    the ship is still alive past the cascade's delay."""
    ship = _ship()
    ship.GetHull().SetCondition(0.0)
    ship.GetHull().SetCondition(500.0)
    effect_queue.boundary()
    assert ship.IsDying() == 0
    assert subsystem_cascade.entries() == []
    subsystem_cascade.advance(_h.SUBSYS_CASCADE_DELAY + 0.5)
    effect_queue.boundary()
    assert ship.GetHull().GetCondition() == 500.0
    assert ship.IsDying() == 0


def test_plant_restored_before_the_boundary_arms_no_breach():
    """Ruling I1 for the breach arm: a plant dipped to 0 and restored before
    the boundary arms nothing."""
    ship = _ship()
    plant = PowerSubsystem("Warp Core")
    plant.SetMaxCondition(100.0)
    plant.SetTargetable(1)
    ship.SetPowerSubsystem(plant)
    plant.SetCondition(0.0)
    plant.SetCondition(50.0)
    effect_queue.boundary()
    assert warp_core_breach.armed() == []
    assert ship.IsDying() == 0


def test_clearing_invincibility_does_not_kill_retroactively():
    """R4: the derelict sat at hull 0 while invincible; making it vulnerable
    kills nothing until the next write leaves a critical subsystem at 0."""
    ship = _ship()
    ship.GetHull().SetCondition(0)
    ship.SetInvincible(1)
    effect_queue.boundary()
    ship.SetInvincible(0)
    effect_queue.boundary()
    assert ship.IsDying() == 0
    ship.DamageSystem(ship.GetHull(), 1.0)
    effect_queue.boundary()
    assert ship.IsDying() == 1


def _exploding(monkeypatch):
    """(source, firing player id) per ET_OBJECT_EXPLODING: the death check
    begins the death in C (Task 12 slice 3), so the death is read off its
    event and the death table, not a ship_death.begin spy."""
    seen = []

    def spy(evt, _orig):
        if evt.GetEventType() == App.ET_OBJECT_EXPLODING:
            seen.append((evt.GetSource(), evt.GetFiringPlayerID()))
        return _orig(evt)
    event_posts.observe(monkeypatch, spy)
    return seen


def test_the_death_carries_the_killer(monkeypatch):
    seen = _exploding(monkeypatch)
    ship = _ship()
    shooter = _ship("Shooter")
    ship.DamageSystem(ship.GetHull(), 5000.0, shooter)
    effect_queue.boundary()
    assert seen == [(ship, shooter.GetObjID())]
    assert [e["ship"] for e in ship_death.entries()] == [ship]
    ship_death.reset()


def test_two_fatal_writes_begin_one_death(monkeypatch):
    seen = _exploding(monkeypatch)
    ship = _ship()
    ship.DamageSystem(ship.GetHull(), 5000.0)
    ship.DamageSystem(ship.GetHull(), 5000.0)
    effect_queue.boundary()
    assert [s for s, _id in seen] == [ship]
    assert [e["ship"] for e in ship_death.entries()] == [ship]
    ship_death.reset()


def test_severed_critical_subsystem_kills(monkeypatch):
    """R2: a part carrying a critical subsystem severs -> the ship dies at
    the boundary (the old severance bypass is closed)."""
    # The severance is C (Task 12 slice 3d): the part comes from the
    # subsystem's physical parent (physical_parents.property_of, still
    # Python and called by name), on a real mounted critical subsystem.
    from engine.appc import part_severance, physical_parents
    ship = _ship()
    sensor = SensorSubsystem("Sensor Array")
    sensor.SetMaxCondition(100.0)
    sensor.SetCritical(1)
    _sm.put(sensor, _position=TGPoint3(0.0, 1.0, 0.0))
    ship.SetSensorSubsystem(sensor)

    class _OnSaucer:
        def GetPhysicalParent(self):
            return "saucer"

        def GetName(self):
            return "Sensor Array"
    monkeypatch.setattr(physical_parents, "property_of",
                        lambda s: _OnSaucer() if s is sensor else None)
    assert part_severance._destroy_subsystems_on_part(ship, "saucer") == [
        sensor]
    assert sensor.GetCondition() == 0.0
    effect_queue.boundary()
    assert ship.IsDying() == 1


# ── where the boundary is ─────────────────────────────────────────────────────

def test_a_headless_game_loop_tick_is_a_boundary():
    from engine.core.loop import GameLoop
    ship = _ship()
    ship.GetHull().SetCondition(0.0)
    GameLoop().tick()
    assert ship.IsDying() == 1


def test_a_host_owned_game_loop_tick_leaves_the_check_to_the_host():
    """Live, the boundary is the host's per-tick combat flush
    (host_loop._combat_tick_boundary), so a GameLoop the host drives does not
    drain: a script's write waits for the flush."""
    from engine.core.loop import GameLoop
    ship = _ship()
    ship.GetHull().SetCondition(0.0)
    GameLoop(owns_boundary=False).tick()
    assert ship.IsDying() == 0
    effect_queue.boundary()
    assert ship.IsDying() == 1


def test_reset_drops_pending_checks():
    ship = _ship()
    ship.GetHull().SetCondition(0.0)
    effect_queue.reset()
    effect_queue.boundary()
    assert ship.IsDying() == 0


# ── M4: the hold-and-boundary rules on the queue ─────────────────────────────
# (Task review M4 ran these on the native queue and on the Python list
# effect_queue fell back to without the native module. Stage 9+10 Task D4
# deleted that fallback, _PyQueue, with the Python drain: configure-first,
# the queue binding always exists. They run on the one queue.)

def test_kill_gon_dev_still_survives_the_boundary():
    ship = _ship()
    ship.GetHull().SetCondition(0)
    assert ship.IsDying() == 0               # held, not delivered at once
    ship.SetInvincible(1)
    effect_queue.boundary()
    assert ship.IsDying() == 0


def test_a_kill_waits_for_the_boundary(monkeypatch):
    import App
    order = []
    orig = App.g_kEventManager.AddEvent

    def spy(evt, _orig=orig):
        if evt.GetEventType() in (App.ET_OBJECT_EXPLODING, App.ET_WEAPON_HIT):
            order.append(evt.GetEventType())
        return _orig(evt)

    event_posts.observe(monkeypatch, spy)
    ship = _ship()
    _drop_shields(ship)
    apply_hit(ship, 5000.0, TGPoint3(0, 10, 0), source=None)
    assert order == [] and ship.IsDying() == 0
    effect_queue.boundary()
    assert ship.IsDying() == 1
    assert order == [App.ET_OBJECT_EXPLODING, App.ET_WEAPON_HIT]   # R2


def test_a_session_end_still_holds_damage():
    ship = _ship()
    ship.GetHull().SetCondition(0.0)
    with effect_queue.session():
        pass
    assert ship.IsDying() == 0
    effect_queue.boundary()
    assert ship.IsDying() == 1
