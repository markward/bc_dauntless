"""The native setters' "cannot hold" refusals: ONE C helper
(native/src/host/refusals.h; checkpoint A sweep A6-1, 13r-m8, R-t14-4).

Pins: the TypeError text is the deleted native_combat._cannot_hold's,
`"%s cannot hold %r: %s" % (name, type(value).__name__, why)` (the type name
QUOTED, as %r printed it), for the ship setters and the AI node members
alike; each refusal is counted once in native_combat.setter_refusals()
under the field's name; and a speed setpoint whose frame is no exact double
(ShipClass.SetSpeed) is a counted refusal too.
"""
import pytest

from engine.appc import native_combat as nc
from engine.appc.ai import PlainAI
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from tests.helpers import ai_fields


def _count(name):
    return nc.setter_refusals().get(name, 0)


def test_a_ship_int_field_refusal_quotes_the_type_and_counts():
    ship = ShipClass()
    before = _count("_alert_level")
    with pytest.raises(TypeError) as e:
        ship.SetAlertLevel(2 ** 64)
    assert str(e.value) == (
        "_alert_level cannot hold 'int': does not fit the int64 row")
    assert _count("_alert_level") == before + 1


def test_an_ai_member_refusal_quotes_the_type_and_counts():
    node = PlainAI()
    before = _count("_status")
    with pytest.raises(TypeError) as e:
        ai_fields.put(node, "_status", 2.5)
    assert str(e.value) == "_status cannot hold 'float': not integral"
    assert _count("_status") == before + 1


@pytest.mark.parametrize("frame", [2 ** 60 + 1, 2 ** 2000])
def test_an_inexact_setpoint_frame_is_a_counted_refusal(frame):
    ship = ShipClass()
    ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), 1)
    before = _count("_speed_setpoint")
    with pytest.raises(TypeError, match="not exact as a double"):
        ship.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), frame)
    assert _count("_speed_setpoint") == before + 1
    assert ship.GetSpeedSetpoint()[0] == 2.0
