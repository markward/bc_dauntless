"""The death check and DamageableObject's DamageSystem / DestroySystem are C
(C runtime phase 2 Task 12 slice 3; native/src/host/death_native.h).

Pins: the deleted Python (engine/appc/death_check.py, objects.write_condition
/ _route_zero_crossing / _begin_death / _is_critical) is gone and the two
methods are the method table's C functions; on REAL ships, a write that
takes a subsystem across 0 is decided at the tick boundary -- the hull
schedules the subsystem cascade and begins the death, a targetable power
plant arms the warp-core breach and kills, an invincible ship and a
subsystem restored before the boundary do nothing; the destroyed-plant
trigger is the same seam; the hull cascade's fire destroys through the C
DestroySystem, never a patched one (programme spec §3.2), and the death
schedule recorder's seam (`_test_death_spy`) stands in for it.
"""
import importlib

import pytest

import _dauntless_host as _h

from engine.appc import (effect_queue, ship_death, subsystem_cascade,
                         warp_core_breach)
from engine.appc import objects
from engine.appc.objects import DamageableObject
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import HullSubsystem, PowerSubsystem, SensorSubsystem


@pytest.fixture(autouse=True)
def _clean():
    for m in (effect_queue, warp_core_breach, subsystem_cascade, ship_death):
        m.reset()
    yield
    _h._test_death_spy(None)
    for m in (effect_queue, warp_core_breach, subsystem_cascade, ship_death):
        m.reset()


def _ship(name="Victim", hull_max=100.0, plant_max=100.0):
    ship = ShipClass_Create(name)
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(hull_max)
    hull.SetCritical(1)
    ship.SetHull(hull)
    plant = PowerSubsystem("Warp Core")
    plant.SetMaxCondition(plant_max)
    ship.SetPowerSubsystem(plant)
    return ship, hull, plant


def _dying(ship):
    return any(e["ship"] is ship for e in ship_death.entries())


# ── The Python is gone ──────────────────────────────────────────────────────

def test_the_death_check_module_is_deleted():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("engine.appc.death_check")
    for name in ("write_condition", "_route_zero_crossing", "_begin_death",
                 "_is_critical"):
        assert not hasattr(objects, name), name


def test_damage_and_destroy_system_are_c_methods():
    for name in ("DamageSystem", "DestroySystem"):
        attr = DamageableObject.__dict__[name]
        assert type(attr).__name__ == "method_descriptor", name
    assert objects._is_targetable is _h.death_is_targetable


# ── DamageSystem / DestroySystem on real ships ──────────────────────────────

def test_damage_system_floors_and_kills_at_the_boundary():
    ship, hull, _plant = _ship()
    ship.DamageSystem(hull, 30.0)
    assert hull.GetCondition() == 70.0
    ship.DamageSystem(hull, 500.0)
    assert hull.GetCondition() == 0.0
    assert not _dying(ship) and ship.IsDying() == 0      # not in the write
    effect_queue.boundary()
    assert _dying(ship) and ship.IsDying() == 1
    assert [e["ship"] for e in subsystem_cascade.entries()] == [ship]
    assert warp_core_breach.armed() == []


def test_damage_system_ignores_none_and_non_positive_amounts():
    ship, hull, _plant = _ship()
    ship.DamageSystem(None, 10.0)
    ship.DamageSystem(hull, 0.0)
    ship.DamageSystem(hull, -5)
    assert hull.GetCondition() == 100.0
    with pytest.raises(ValueError):
        ship.DamageSystem(hull, "lots")


def test_damage_system_takes_its_arguments_by_keyword():
    ship, hull, _plant = _ship()
    ship.DamageSystem(subsystem=hull, amount=25.0, source=None)
    assert hull.GetCondition() == 75.0


def test_destroy_system_on_a_targetable_plant_arms_the_breach_and_kills():
    ship, _hull, plant = _ship()
    ship.DestroySystem(plant)
    assert plant.GetCondition() == 0.0 and plant.IsDestroyed()
    effect_queue.boundary()
    assert warp_core_breach.armed() == [ship]
    assert _dying(ship)                       # a destroyed plant kills (manual p.16)


def test_a_non_targetable_plant_neither_breaches_nor_kills():
    ship, _hull, plant = _ship()
    plant.SetTargetable(0)
    ship.DestroySystem(plant)
    effect_queue.boundary()
    assert warp_core_breach.armed() == []
    assert not _dying(ship)


def test_a_non_critical_subsystem_at_zero_does_not_kill():
    ship, _hull, _plant = _ship()
    sensors = SensorSubsystem("Sensors")
    sensors.SetMaxCondition(50.0)
    ship.SetSensorSubsystem(sensors)
    ship.DestroySystem(sensors)
    effect_queue.boundary()
    assert sensors.GetCondition() == 0.0
    assert not _dying(ship) and subsystem_cascade.entries() == []


def test_an_invincible_ship_neither_cascades_nor_dies():
    ship, hull, _plant = _ship()
    ship.DestroySystem(hull)
    ship.SetInvincible(1)                     # before the boundary (E3M5)
    effect_queue.boundary()
    assert not _dying(ship) and subsystem_cascade.entries() == []


def test_a_subsystem_restored_before_the_boundary_does_nothing():
    ship, hull, _plant = _ship()
    ship.DestroySystem(hull)
    hull.SetCondition(100.0)                  # ruling I1
    effect_queue.boundary()
    assert not _dying(ship) and subsystem_cascade.entries() == []


def test_the_killer_reaches_the_exploding_event(monkeypatch):
    import App
    ship, hull, _plant = _ship()
    killer, _h2, _p2 = _ship("Killer")
    seen = []
    add = App.g_kEventManager.AddEvent

    def spy(evt):
        if evt.GetEventType() == App.ET_OBJECT_EXPLODING:
            seen.append(evt.GetFiringPlayerID())
        return add(evt)
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", spy)
    ship.DamageSystem(hull, 1000.0, killer)
    effect_queue.boundary()
    assert seen == [killer.GetObjID()]


# ── A subsystem that is no ShipSubsystem (a double) ─────────────────────────

class _Sub:
    def __init__(self, cond, critical=False):
        self.c = cond
        self.crit = critical

    def GetCondition(self):
        return self.c

    def SetCondition(self, v):
        self.c = v

    def IsCritical(self):
        return 1 if self.crit else 0


def test_a_double_is_written_through_its_setcondition_and_checked():
    ship, _hull, _plant = _ship()
    sub = _Sub(40, critical=True)
    ship.DamageSystem(sub, 15)
    assert sub.c == 25.0
    ship.DamageSystem(sub, 100)
    assert sub.c == 0.0
    effect_queue.boundary()
    assert _dying(ship)


def test_a_double_already_at_zero_and_not_critical_reports_nothing():
    ship, _hull, _plant = _ship()
    sub = _Sub(0.0)
    ship.DestroySystem(sub)
    assert sub.c == 0.0
    effect_queue.boundary()
    assert not _dying(ship)


# ── The destroyed-plant trigger and the hull cascade ────────────────────────

def test_the_breach_delivery_takes_the_one_death_path():
    from tests.helpers import sub_members as _sm
    ship, _hull, plant = _ship()
    _sm.put(plant, _condition=0.0)     # raw: no write of its own reported
    effect_queue.emit(effect_queue.BREACH, plant)
    effect_queue.boundary()
    assert warp_core_breach.armed() == [ship]
    assert _dying(ship)


def test_the_cascade_destroys_through_c_never_a_patched_method():
    ship, hull, plant = _ship()
    sensors = SensorSubsystem("Sensors")
    sensors.SetMaxCondition(50.0)
    ship.SetSensorSubsystem(sensors)
    seen = []
    ship.DestroySystem = lambda s: seen.append(s)      # Python callers only
    subsystem_cascade.schedule(ship)
    subsystem_cascade.advance(subsystem_cascade.CASCADE_DELAY + 0.1)
    assert seen == []
    for s in (hull, plant, sensors):
        assert s.GetCondition() == 0.0 and s.IsDestroyed(), s.GetName()


def test_the_recorder_seam_stands_in_for_the_cascade_destroy():
    ship, hull, plant = _ship()
    calls = []
    _h._test_death_spy(lambda kind, *args: calls.append((kind,) + args))
    subsystem_cascade.schedule(ship)
    subsystem_cascade.advance(subsystem_cascade.CASCADE_DELAY + 0.1)
    assert calls[:2] == [("DestroySystem", ship, hull),
                         ("DestroySystem", ship, plant)]
    assert hull.GetCondition() == 100.0          # the seam replaced the write


# ── The blast queue and the detached parts ──────────────────────────────────

def test_the_blast_queue_and_detached_parts_are_c():
    from engine.appc import internal_blast, part_severance
    assert internal_blast.queue is _h.death_queue_blast
    assert part_severance.detached_parts is _h.death_detached_parts
    assert part_severance.is_detached is _h.death_is_detached


def test_a_destroyed_subsystem_of_a_real_ship_queues_its_blast():
    from engine.appc import internal_blast
    internal_blast.reset()
    ship, hull, _plant = _ship()
    sensors = SensorSubsystem("Sensors")
    sensors.SetMaxCondition(50.0)
    sensors.SetRadius(0.5)
    ship.SetSensorSubsystem(sensors)
    try:
        internal_blast.queue(hull)                     # the hull: a death
        assert internal_blast.entries() == []
        internal_blast.queue(sensors)
        (e,) = internal_blast.entries()
        assert e["ship"] is ship and e["sub"] is sensors
        assert e["radius"] == 0.5 * internal_blast.RADIUS_SCALE
        ship.SetDying(True)
        internal_blast.queue(sensors)                  # a dying ship: none
        assert len(internal_blast.entries()) == 1
    finally:
        internal_blast.reset()


def test_detached_parts_is_made_once_and_kept_on_the_ship():
    from engine.appc import part_severance
    ship, _hull, _plant = _ship()
    assert "_parts_detached" not in ship.__dict__
    d = part_severance.detached_parts(ship)
    assert d == set() and ship.__dict__["_parts_detached"] is d
    assert part_severance.detached_parts(ship) is d
    d.add("wing")
    assert part_severance.is_detached(ship, "wing") is True
    assert part_severance.is_detached(ship, "tail") is False

    class _Refuses:
        def __setattr__(self, k, v):
            raise TypeError("no")
    r = part_severance.detached_parts(_Refuses())
    assert r == set()
