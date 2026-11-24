"""Tactical concealment in the AI detection gate — TDD test suite.

Tests are written against the REAL can_detect(observer, target) signature
(no base_range= param), with real ships in a real set holding a real
MetaNebula: every query is answered by the native kernel
(no_python_sensor_rules).

The ships model no sensor subsystem (a bare ShipClass), so they get the
`sensorless_range_gu` dial and a few-hundred-GU gap is always within range;
RANGE is not the limiter and these tests cleanly isolate the concealment
mechanics.
"""
import pytest

import App
from engine.appc import sensor_detection as sd
from engine.appc.ships import ShipClass
from tests.helpers.sensor_refusals import no_python_sensor_rules  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_python_sensor_rules")


def _Ship(name, x, y, z, set_):
    """A real sensor-less ship at (x, y, z) in `set_`."""
    ship = ShipClass()
    ship.SetName(name)
    ship.SetTranslateXYZ(float(x), float(y), float(z))
    set_.AddObjectToSet(ship, name)
    assert ship.GetSensorSubsystem() is None
    return ship


def _set_with_dense_nebula():
    """A set containing one sphere-nebula at the origin (r=200 GU).

    Dials: gain=3.0, floor=0.0 → even moderate fbm output exceeds the
    LOCK_BREAK_T=0.6 threshold at the sphere centre.
    """
    s = App.SetClass_Create()
    n = App.MetaNebula_Create(0.5, 0.5, 0.7, 145.0, 1.0, "i.tga", "e.tga")
    n.SetupDamage(0.0, 0.0)
    n.AddNebulaSphere(0.0, 0.0, 0.0, 200.0)
    # High gain + zero floor → dense at the core
    n.SetFbmDials(0.02, 3.0, 0.0)
    s.AddObjectToSet(n, "neb")
    return s, n


def test_concealment_zero_outside_nebula():
    """A ship far outside any nebula sphere has zero concealment."""
    s, n = _set_with_dense_nebula()
    ship = _Ship("P", 5000.0, 0.0, 0.0, s)   # far outside (sphere r=200)
    assert sd.concealment_at(ship) == 0.0


def test_concealment_high_in_dense_core():
    """A ship at the sphere centre gets high concealment (>0.5)."""
    s, n = _set_with_dense_nebula()
    ship = _Ship("P", 0.0, 0.0, 0.0, s)       # dead centre
    assert sd.concealment_at(ship) > 0.5


def test_can_detect_blocked_when_target_concealed():
    """A deeply-concealed target at point-blank range cannot be detected.

    Both ships have no sensor subsystem (the `sensorless_range_gu` dial), so
    range is not the reason detection fails — concealment is.
    """
    s, n = _set_with_dense_nebula()
    # The hysteresis latch starts clean: tests/conftest.py's autouse
    # _reset_leakable_engine_globals clears it for every test.
    observer = _Ship("E", 0.0, 0.0, 300.0, s)
    hidden = _Ship("P", 0.0, 0.0, 0.0, s)     # in the dense core
    assert sd.can_detect(observer, hidden) is False
    # Concealment, not range: with the nebula gate off the same pair detects.
    assert sd.can_detect(observer, hidden, apply_concealment=False) is True


def test_can_detect_succeeds_in_clear_space():
    """Two ships well outside the nebula sphere can detect each other."""
    s, n = _set_with_dense_nebula()
    observer = _Ship("E", 0.0, 0.0, 5300.0, s)
    visible = _Ship("P", 0.0, 0.0, 5000.0, s)  # both far outside (sphere r=200)
    assert sd.can_detect(observer, visible) is True
