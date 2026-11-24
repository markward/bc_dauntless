"""Sensor range scales by GetNormalPowerPercentage (power factor); shield regen does not."""
import pytest

from tests.helpers import sub_members as _sm
from engine.appc.ships import ShipClass
from engine.appc.subsystems import ShieldSubsystem, SensorSubsystem
from tests.helpers.sensor_refusals import no_python_sensor_rules  # noqa: F401
from tests.helpers.subsystem_stage import tick_subsystem

# Every sensor query here is answered by the native kernel.
pytestmark = pytest.mark.usefixtures("no_python_sensor_rules")


def _ship_with(sensors):
    """A real ship whose sensor subsystem is `sensors`."""
    ship = ShipClass()
    ship.SetSensorSubsystem(sensors)
    return ship


def test_shield_regen_ignores_power_factor():
    """Regen does NOT scale with the generator's power factor: measured on
    the original exe, a face at 50 % climbs at the same 9.2–9.5/s with the
    generator at 50 % power wanted (stbc-oracle bible §5.3 S5,
    `regen_power50_face50`). Sensor range still scales (below)."""
    ss = ShieldSubsystem("Shield Generator")
    ss.TurnOn()
    ss.SetMaxShields(ss.FRONT_SHIELDS, 100.0)
    ss.SetCurShields(ss.FRONT_SHIELDS, 0.0)
    ss.SetShieldChargePerSecond(ss.FRONT_SHIELDS, 10.0)
    _sm.put(ss, _power_factor=0.5)
    tick_subsystem(ss, 1.0)
    assert abs(ss.GetCurShields(ss.FRONT_SHIELDS) - 10.0) < 1e-9
    _sm.put(ss, _power_factor=1.25)
    tick_subsystem(ss, 1.0)
    assert abs(ss.GetCurShields(ss.FRONT_SHIELDS) - 20.0) < 1e-9


def test_sensor_range_scales_with_power_factor():
    from engine.appc import sensor_detection
    sen = SensorSubsystem("Sensor Array")
    sen.SetBaseSensorRange(100.0)
    ship = _ship_with(sen)
    assert abs(sensor_detection.effective_sensor_range(ship) - 100.0) < 1e-6
    _sm.put(sen, _power_factor=1.25)

    rng = sensor_detection.effective_sensor_range(ship)
    assert abs(rng - 125.0) < 1e-6


def test_shield_regen_at_full_power_unchanged():
    """At factor 1.0 regen is identical to the old formula (regression guard)."""
    ss = ShieldSubsystem("Shield Generator")
    ss.TurnOn()
    ss.SetMaxShields(ss.FRONT_SHIELDS, 100.0)
    ss.SetCurShields(ss.FRONT_SHIELDS, 0.0)
    ss.SetShieldChargePerSecond(ss.FRONT_SHIELDS, 10.0)
    # _power_factor defaults to 1.0 — do not set it explicitly
    tick_subsystem(ss, 1.0)
    assert abs(ss.GetCurShields(ss.FRONT_SHIELDS) - 10.0) < 1e-9


def test_sensor_range_at_full_power_unchanged():
    """At factor 1.0 sensor range is identical to base * condition (regression guard)."""
    from engine.appc import sensor_detection
    sen = SensorSubsystem("Sensor Array")
    sen.SetBaseSensorRange(100.0)
    # _power_factor defaults to 1.0 — do not set it explicitly
    rng = sensor_detection.effective_sensor_range(_ship_with(sen))
    assert abs(rng - 100.0) < 1e-6
