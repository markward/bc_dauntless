"""Radiation's 1/16 s chunk and its outage roll are C (C runtime phase 2
Task 19; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-
objects-design.md §10 "Six small non-goal writers are pulled in too";
native/src/host/radiation_chunk.h).

Pins: RadiationDriver.apply_chunk is the C chunk (no Python copy of the
drain, the absorbing test or the outage roll is left in
engine/appc/radiation.py); the chunk is refused off the main thread first,
nothing drained, the RNG not drawn; a native caller calls the C shield,
hull and immunity methods, never a patch (Mark's option A); the drain and
the roll keep the deleted body's order and values (per-face shields, the
hull, an outage drawn from the driver's RNG).
"""
import random
import threading

import App
import _dauntless_host as _h
from tests.helpers import sub_members as _sm

from engine.appc import radiation
from engine.appc.radiation import RadiationDriver
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import (HullSubsystem, PowerSubsystem,
                                    SensorSubsystem, ShieldSubsystem)
from engine.systems import profile


def _ship(face=500.0, shields_up=True):
    ship = ShipClass_Create("Rad")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(10000.0)
    ship.SetHull(hull)
    sh = ShieldSubsystem("Shield Generator")
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        sh.SetMaxShields(f, 5000.0)
        sh.SetCurrentShields(f, face)
    ship.SetShieldSubsystem(sh)
    sh.TurnOn() if shields_up else sh.TurnOff()
    ship.SetPowerSubsystem(PowerSubsystem("Power"))
    ship.SetSensorSubsystem(SensorSubsystem("Sensors"))
    return ship


def _faces(ship):
    sh = ship.GetShieldSubsystem()
    return [sh.GetCurrentShields(f) for f in range(sh.NUM_SHIELDS)]


class _Counting(random.Random):
    def __init__(self, value):
        super().__init__(1)
        self.value, self.draws = value, 0

    def random(self):
        self.draws += 1
        return self.value


def test_no_python_copy_of_the_chunk_is_left():
    for name in ("_shields_absorbing", "_listed", "HULL_PER_S",
                 "SHIELD_PER_S", "OUTAGE_MEAN_INTERVAL_S", "OUTAGE_MIN_S",
                 "OUTAGE_MAX_S"):
        assert not hasattr(radiation, name), name
    assert not hasattr(RadiationDriver, "_maybe_start_outage")
    assert callable(_h.radiation_apply_chunk)


def test_shields_up_drain_each_face_by_the_chunk():
    ship = _ship(face=500.0)
    d = RadiationDriver(profile.sample_for_object, rng=_Counting(1.0))
    d.apply_chunk(ship, 1.0, 1.0)
    # SHIELD_PER_S 20 x r 1 x m 1 x 1/16 s, per face.
    assert _faces(ship) == [500.0 - 20.0 / 16.0] * 6
    assert ship.GetHull().GetCondition() == 10000.0


def test_shields_down_the_hull_takes_it():
    ship = _ship(shields_up=False)
    d = RadiationDriver(profile.sample_for_object, rng=_Counting(1.0))
    d.apply_chunk(ship, 0.5, 1.0)
    assert _faces(ship) == [500.0] * 6
    assert ship.GetHull().GetCondition() == 10000.0 - 150.0 * 0.5 / 16.0


def test_an_outage_is_drawn_from_the_drivers_rng():
    ship = _ship()
    d = RadiationDriver(profile.sample_for_object, rng=_Counting(0.0))
    d.apply_chunk(ship, 1.0, 1.0)
    (sid, left), = d.active_outages().items()
    out = [s for s in ship.GetSubsystems() if _sm.get(s, "_radiation_out")]
    assert len(out) == 1 and id(out[0]) == sid and 5.0 <= left <= 20.0
    assert not isinstance(out[0], (HullSubsystem, PowerSubsystem))


def test_an_immune_ship_takes_nothing_and_draws_nothing():
    ship = _ship()
    ship.SetHurtable(0)
    rng = _Counting(0.0)
    RadiationDriver(profile.sample_for_object, rng=rng).apply_chunk(
        ship, 1.0, 1.0)
    assert _faces(ship) == [500.0] * 6 and rng.draws == 0


def test_off_main_is_refused_first_nothing_drained_nothing_drawn():
    ship = _ship()
    rng = _Counting(0.0)
    errors = []

    def off(obj):
        try:
            _h.radiation_apply_chunk(obj, 1.0, 1.0, rng)
        except RuntimeError as e:
            errors.append(str(e))
    t = threading.Thread(target=off, args=(ship,))
    t.start()
    t.join()
    assert len(errors) == 1 and "main thread" in errors[0]
    assert _faces(ship) == [500.0] * 6 and rng.draws == 0
    # Checked before anything is asked of the ship.
    asked = []

    class _Spy:
        def IsImmuneToDamage(self):
            asked.append("IsImmuneToDamage")
            return 1
    t = threading.Thread(target=off, args=(_Spy(),))
    try:
        t.start()
    finally:
        t.join()
    assert len(errors) == 2 and "main thread" in errors[1]
    assert asked == []


def test_native_callers_ignore_patched_app_methods(monkeypatch):
    ship = _ship()
    monkeypatch.setattr(ShieldSubsystem, "SetCurrentShields",
                        lambda self, f, v: None)
    monkeypatch.setattr(ShieldSubsystem, "GetCurrentShields",
                        lambda self, f: 0.0)
    monkeypatch.setattr(ShipClass, "IsImmuneToDamage", lambda self: 1)
    RadiationDriver(profile.sample_for_object, rng=_Counting(1.0)).apply_chunk(
        ship, 1.0, 1.0)
    assert _sm.get(ship.GetShieldSubsystem(), "_current_shields") == \
        (500.0 - 20.0 / 16.0,) * 6
