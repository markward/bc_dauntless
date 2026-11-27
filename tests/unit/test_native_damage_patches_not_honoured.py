"""The native damage path has no module- or class-patch guard (spec Part A,
phase 6 A3): a function or stock-class method the native hit and condition
chain stand in for, patched after a class was first seen, is NOT obeyed --
the native chain keeps doing the write. Since Stage 3b (spec 2026-11-13
§4.2, the Appc contract) a class DEFINED with a foreign override is not
obeyed either (its class flags say what it IS: a ShipSubsystem's leaf rules),
nor is a spy on combat.apply_hit (the kernels' hits never reach it; tests
observe the queued HIT_PRESENT / WEAPON_HIT instead). Since Stage 3d (spec
2026-11-14 §4.3, the Appc contract) an instance attribute shadowing a
stood-in method on a condition write's or DamageSystem's subsystem is not
obeyed either (a hit's target never was: phase 6 follow-up 3). What stays is
representability.

Replaces test_native_damage_guard_cache.py (the cached guard is deleted);
the module-function, stock-method and patched-after-first-sight cases are in
test_native_damage_dispatch.py.
"""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.appc import combat
from engine.appc import effect_queue as eq
from engine.appc import native_combat as nc
from engine.appc.projectiles import Torpedo
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import HullSubsystem, SensorSubsystem

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_apply_hit"),
    reason="native damage bindings not built")



@pytest.fixture(autouse=True)
def _clean():
    nc.reset()
    eq.reset()
    yield
    nc.reset()
    eq.reset()


def _sensor(cls=SensorSubsystem, name="NotHonoured"):
    ship = ShipClass_Create(name)
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(500.0)
    ship.SetHull(hull)
    sensor = cls("Sensors")
    sensor.SetMaxCondition(100.0)
    ship.SetSensorSubsystem(sensor)
    nc.configure({})
    return ship, sensor


def _native_write(sensor, value) -> bool:
    """SetCondition(value): True when the native chain did it."""
    before = nc.damage_counts()
    sensor.SetCondition(value)
    after = nc.damage_counts()
    return after["conditions"] == before["conditions"] + 1


def test_the_native_condition_write_feeds_the_watcher_record():
    """The condition write moves the watcher's record in C (watcher.h
    deliver_crossed), with no Python watcher method on the path to patch
    (T20 slice 20-Xa; 20-W review Y M-2: the patch of `_update` this test
    carried was read by nothing, so it pinned nothing; renamed to what it
    pins)."""
    _ship, sensor = _sensor()
    sensor.GetConditionWatcher()
    assert _native_write(sensor, 90.0)
    assert _native_write(sensor, 80.0)
    assert sensor.GetConditionWatcher().GetWatchedVariable() == 0.8


def test_a_class_defined_with_a_foreign_override_is_not_honoured():
    """Stage 3b §4.2: a class whose predicate is its own is walked by what
    it IS (a ShipSubsystem: the leaf rules); the native chain does its
    writes and never calls the override."""
    calls = []

    class OddSensor(SensorSubsystem):
        def IsDisabled(self):
            calls.append(1)
            return SensorSubsystem.IsDisabled(self)
    _ship, odd = _sensor(OddSensor, "NotHonouredOdd")
    calls.clear()
    assert _native_write(odd, 90.0)
    assert odd.GetCondition() == 90.0
    assert calls == []


def test_the_kernels_context_ignores_patched_arithmetic(monkeypatch):
    _sensor()
    assert _h.test_kdmg_ctx("phaser", None)["ok"]
    monkeypatch.setattr(Torpedo, "GetDamageRadiusFactor",
                        lambda self: 1.0)
    assert _h.test_kdmg_ctx("torpedo", None)["ok"]


def test_a_spy_on_apply_hit_is_not_obeyed(monkeypatch):
    """Stage 3b §4.2: a spy on combat.apply_hit no longer makes the kernels'
    context not ok (the gate that sent every pulse and hit through it is
    deleted)."""
    _sensor()
    real = combat.apply_hit
    monkeypatch.setattr(combat, "apply_hit",
                        lambda *a, **k: real(*a, **k))
    assert _h.test_kdmg_ctx("torpedo", None)["ok"]
    assert _h.test_kdmg_ctx("phaser", None)["ok"]
    assert not hasattr(nc, "_kdmg_apply_hit_stock")


def test_instance_patch_not_honoured():
    """Stage 3d §4.3 (the Appc contract; it used to be obeyed): an
    instance-level `_set_condition` / `DamageSystem` / predicate on a
    subsystem is not called by native_combat.set_condition /
    damage_system; the native chain writes the row."""
    ship, sensor = _sensor(name="InstancePatch")
    got = []
    sensor._set_condition = lambda *a, **k: got.append(("set", a))
    sensor.DamageSystem = lambda *a, **k: got.append(("dmg", a))
    sensor.IsDisabled = lambda: got.append("pred") or 1
    assert nc.set_condition(sensor, 70.0) is True
    assert sensor.GetCondition() == 70.0
    assert nc.damage_system(ship, sensor, 5.0) is True
    assert sensor.GetCondition() == 65.0
    assert got == []
    assert nc.damage_counts()["fallbacks"] == 0
