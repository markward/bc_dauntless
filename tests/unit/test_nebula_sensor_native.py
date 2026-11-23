"""A ship's nebula sensor scale is C (C runtime phase 2 Task 16; spec
docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§3 "Pulled in", recon r4 A7).

The saved base range and its flag are the ship's native record members
(mirror.h ObjectRow nebula_sensor_saved / nebula_sensor_base), read and
written only by `_dauntless_host.nebula_sensor_scale` /
`nebula_sensor_restore` (native/src/host/nebula_sensor.h), which the
nebula deliveries (engine/appc/nebula_runtime.py deliver_enter / _exit /
_restore) call. No Python attribute holds them, and a patch of the
sensor's Get/SetBaseSensorRange is not what the C path calls (programme
spec §3.2). The behaviour contract is p2_nebula_sensor (overlapping
nebulae restore the full range on leaving one: ruling T3-1, like for
like).
"""
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import nebula_runtime
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import SensorSubsystem


def _ship(base=2000.0):
    s = ShipClass_Create("NebSensor")
    sensor = SensorSubsystem("Sensors")
    sensor.SetBaseSensorRange(base)
    s.SetSensorSubsystem(sensor)
    return s, sensor


def test_no_python_attribute_holds_the_saved_range():
    for name in ("_nebula_sensor_saved", "_nebula_sensor_base"):
        assert name not in vars(ShipClass)
    for name in ("_scale_sensor", "_restore_sensor"):
        assert not hasattr(nebula_runtime, name)


def test_scale_saves_the_base_once_and_restore_puts_it_back():
    s, sensor = _ship()
    assert _h.nebula_sensor_state(s) == (False, 0.0)
    _h.nebula_sensor_scale(s, 0.25)
    assert sensor.GetBaseSensorRange() == 500.0
    assert _h.nebula_sensor_state(s) == (True, 2000.0)
    # Already scaled: a second nebula's density is not applied.
    _h.nebula_sensor_scale(s, 0.5)
    assert sensor.GetBaseSensorRange() == 500.0
    _h.nebula_sensor_restore(s)
    assert sensor.GetBaseSensorRange() == 2000.0
    assert _h.nebula_sensor_state(s) == (False, 2000.0)
    # Nothing saved: restore changes nothing.
    sensor.SetBaseSensorRange(1234.0)
    _h.nebula_sensor_restore(s)
    assert sensor.GetBaseSensorRange() == 1234.0


@pytest.mark.parametrize("density,want", [(-1.0, 0.0), (7.0, 2000.0),
                                          (0.5, 1000.0)])
def test_the_density_is_clamped_to_zero_one(density, want):
    s, sensor = _ship()
    _h.nebula_sensor_scale(s, density)
    assert sensor.GetBaseSensorRange() == want


def test_a_ship_with_no_sensor_saves_nothing():
    s = ShipClass_Create("NoSensor")
    s.SetSensorSubsystem(None)
    _h.nebula_sensor_scale(s, 0.5)
    assert _h.nebula_sensor_state(s) == (False, 0.0)


def test_a_patched_sensor_method_is_not_what_the_c_path_calls(monkeypatch):
    s, sensor = _ship()
    calls = []
    monkeypatch.setattr(SensorSubsystem, "GetBaseSensorRange",
                        lambda self: calls.append("get") or 9.0)
    monkeypatch.setattr(SensorSubsystem, "SetBaseSensorRange",
                        lambda self, v: calls.append("set"))
    _h.nebula_sensor_scale(s, 0.5)
    _h.nebula_sensor_restore(s)
    assert calls == []
    monkeypatch.undo()
    assert sensor.GetBaseSensorRange() == 2000.0


def test_off_the_main_thread_nothing_is_written(monkeypatch):
    s, sensor = _ship()
    from engine.appc import native_combat
    monkeypatch.setattr(native_combat, "_MAIN_IDENT",
                        threading.get_ident() + 1)
    with pytest.raises(RuntimeError, match="main thread"):
        _h.nebula_sensor_scale(s, 0.5)
    with pytest.raises(RuntimeError, match="main thread"):
        _h.nebula_sensor_restore(s)
    monkeypatch.undo()
    assert sensor.GetBaseSensorRange() == 2000.0
    assert _h.nebula_sensor_state(s) == (False, 0.0)


def test_the_deliveries_scale_and_restore_through_c():
    s, sensor = _ship()
    neb = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 0.5, "i.tga", "e.tga")
    nebula_runtime.deliver_enter(neb, s, False, 0.0, 0.0)
    assert sensor.GetBaseSensorRange() == 1000.0
    nebula_runtime.deliver_exit(neb, s)
    assert sensor.GetBaseSensorRange() == 2000.0
    nebula_runtime.deliver_enter(neb, s, False, 0.0, 0.0)
    nebula_runtime.deliver_restore(s)
    assert sensor.GetBaseSensorRange() == 2000.0
    assert _h.nebula_sensor_state(s)[0] is False


def _phaser():
    from engine.appc.weapon_subsystems import PhaserBank
    return PhaserBank("Phaser")


def test_a_non_sensor_in_the_sensor_slot_reads_as_no_sensor():
    """Checkpoint A sweep (M2, T15-2 F7): a sensor slot holding another
    kind of subsystem (a phaser bank) is treated as no sensor -- nothing
    saved, the bank untouched -- not a C++ kind mismatch escaping the raw
    C function (std::terminate)."""
    s = ShipClass_Create("NebPhaser")
    bank = _phaser()
    s.SetSensorSubsystem(bank)
    assert _h.nebula_sensor_scale(s, 0.5) is None
    assert _h.nebula_sensor_state(s) == (False, 0.0)
    assert _h.nebula_sensor_restore(s) is None
    assert _h.nebula_sensor_state(s) == (False, 0.0)


def test_a_saved_range_is_dropped_when_the_slot_now_holds_a_non_sensor():
    """Scaled with a real sensor, then the slot handed to a phaser bank:
    the restore clears the saved flag and writes nothing to the bank."""
    s, sensor = _ship()
    _h.nebula_sensor_scale(s, 0.25)
    assert _h.nebula_sensor_state(s) == (True, 2000.0)
    s.SetSensorSubsystem(_phaser())
    assert _h.nebula_sensor_restore(s) is None
    assert _h.nebula_sensor_state(s) == (False, 2000.0)
    assert sensor.GetBaseSensorRange() == 500.0
